from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from wingdex_pipeline.sources.nhl import (
    FetchedBoxscore,
    NHLFixtureSource,
    list_finished_games,
    parse_boxscore,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "nhl"


def _load(filename: str) -> dict:
    with (FIXTURE_DIR / filename).open("r", encoding="utf-8") as f:
        return json.load(f)


class TestListFinishedGames:
    def test_only_finished_regular_season_games_are_returned(self) -> None:
        schedule = _load("schedule_det.json")
        finished = list_finished_games(schedule, "DET")
        # The fixture has 1 real finished regular-season game (gameState
        # "OFF", gameType 2) and 2 real finished *preseason* games
        # (gameState "FINAL", gameType 1). Only the former should survive.
        assert {g["id"] for g in finished} == {2026020521}
        assert all(g["gameType"] == 2 for g in finished)
        assert all(g["gameState"] == "OFF" for g in finished)

    def test_results_are_sorted_chronologically(self) -> None:
        schedule = _load("schedule_det.json")
        finished = list_finished_games(schedule, "DET")
        dates = [g["gameDate"] for g in finished]
        assert dates == sorted(dates)


class TestParseBoxscore:
    @pytest.fixture
    def fetched(self):
        # Go through NHLFixtureSource (not a raw json.load) so these tests
        # exercise the same provenance path (source_endpoint + raw bytes
        # for hashing) that the live source and ingest.py use.
        return NHLFixtureSource(FIXTURE_DIR).get_boxscore(2026020521)

    def test_det_is_home_and_opponent_is_fla(self, fetched) -> None:
        doc = parse_boxscore(
            fetched, season="20262027", team="DET", fetched_at="2026-12-15T00:00:00+00:00"
        )
        assert doc.home_away == "home"
        assert doc.team == "DET"
        assert doc.opponent == "FLA"
        assert doc.game_id == 2026020521
        assert doc.league == "nhl"

    def test_skater_count_matches_trimmed_fixture(self, fetched) -> None:
        doc = parse_boxscore(fetched, season="20262027", team="DET", fetched_at="now")
        # Trimmed fixture keeps 3 forwards + 2 defense for DET.
        assert len(doc.skaters) == 5
        assert len(doc.goalies) == 2

    def test_toi_parsed_to_seconds(self, fetched) -> None:
        doc = parse_boxscore(fetched, season="20262027", team="DET", fetched_at="now")
        dach = next(s for s in doc.skaters if s.name == "K. Dach")
        assert dach.toi_seconds == 12 * 60 + 26  # real observed value: "12:26"

    def test_position_group_assigned(self, fetched) -> None:
        doc = parse_boxscore(fetched, season="20262027", team="DET", fetched_at="now")
        dach = next(s for s in doc.skaters if s.name == "K. Dach")
        assert dach.position == "C"
        assert dach.position_group == "forward"
        chiarot = next(s for s in doc.skaters if s.name == "B. Chiarot")
        assert chiarot.position == "D"
        assert chiarot.position_group == "defense"

    def test_goalie_decision_and_toi(self, fetched) -> None:
        doc = parse_boxscore(fetched, season="20262027", team="DET", fetched_at="now")
        postava = next(g for g in doc.goalies if g.name == "M. Postava")
        assert postava.decision == "O"
        assert postava.toi_seconds == 19 * 60 + 59

    def test_team_not_in_game_raises(self, fetched) -> None:
        with pytest.raises(ValueError):
            parse_boxscore(fetched, season="20262027", team="TOR", fetched_at="now")

    def test_giveaways_and_takeaways_present_for_nhl(self, fetched) -> None:
        doc = parse_boxscore(fetched, season="20262027", team="DET", fetched_at="now")
        dach = next(s for s in doc.skaters if s.name == "K. Dach")
        assert dach.giveaways is not None
        assert dach.takeaways is not None

    def test_provenance_fields_are_populated(self, fetched) -> None:
        doc = parse_boxscore(
            fetched, season="20262027", team="DET", fetched_at="2026-12-15T00:00:00+00:00"
        )
        assert doc.source_endpoint == (
            "https://api-web.nhle.com/v1/gamecenter/2026020521/boxscore"
        )
        assert doc.fetched_at == "2026-12-15T00:00:00+00:00"
        assert re.fullmatch(r"[0-9a-f]{64}", doc.raw_response_hash)

    def test_raw_response_hash_matches_sha256_of_exact_fixture_bytes(self, fetched) -> None:
        # The hash must be computed over the raw bytes as received, before
        # parsing -- not over some re-serialized/re-ordered version of the
        # JSON, which could differ byte-for-byte from what the API sent.
        doc = parse_boxscore(fetched, season="20262027", team="DET", fetched_at="now")
        raw_bytes = (FIXTURE_DIR / "boxscore_2026020521.json").read_bytes()
        assert doc.raw_response_hash == hashlib.sha256(raw_bytes).hexdigest()

    def test_mid_season_trade_does_not_contaminate_per_game_team_scoping(self, fetched) -> None:
        # Real-world case: Kirby Dach was traded from MTL to DET mid-season
        # this year -- his season peer totals carry teamAbbrevs "MTL,DET"
        # (see test_peers.py). Per-game ingestion is scoped to one team per
        # call (ingest_team_games(..., team="DET") only ever fetches DET's
        # own schedule/boxscores), so every file under data/nhl/det/games/
        # is inherently a Detroit game, and every skater row inside it is
        # that player's stats *as a Detroit player, in that specific game*.
        # There's deliberately no separate per-skater team field: the
        # document-level `team` already is the per-game team. A rolling
        # trend built by reading every file in this directory for a given
        # player_id is automatically scoped to "games with Detroit" --
        # Dach's pre-trade Montreal games were never ingested into this
        # directory, because we never fetch MTL's schedule or boxscores.
        doc = parse_boxscore(fetched, season="20262027", team="DET", fetched_at="now")
        assert doc.team == "DET"
        dach = next(s for s in doc.skaters if s.name == "K. Dach")
        assert dach is not None


def _minimal_boxscore(*, det_goalie_rows: list[dict]) -> dict:
    """The smallest raw boxscore shape parse_boxscore needs, with DET as
    the home team and a caller-supplied set of raw goalie rows."""
    return {
        "id": 1,
        "gameDate": "2026-12-01",
        "awayTeam": {"abbrev": "FLA"},
        "homeTeam": {"abbrev": "DET"},
        "playerByGameStats": {
            "homeTeam": {"forwards": [], "defense": [], "goalies": det_goalie_rows},
            "awayTeam": {"forwards": [], "defense": [], "goalies": []},
        },
    }


def _fetched(raw: dict) -> FetchedBoxscore:
    return FetchedBoxscore(data=raw, raw_bytes=b"{}", source_endpoint="test")


class TestNonParticipatingBackupGoalieExcluded:
    """Real quirk confirmed against live (not fixture) data during the
    owner's Phase 2 review: every DRESSED goalie appears in
    `playerByGameStats...goalies[]`, including a backup who never left
    the bench for an entire game -- with a `"00:00"` (or entirely
    omitted) `toi` and all-zero stats. Carried through as-is, this
    inflates every goalie's "games played with this team" (and the
    games fed into the rolling-window trend) by every game his backup
    merely dressed for, not just the ones he actually played in.
    """

    STARTER_ROW = {
        "playerId": 2,
        "name": {"default": "Starter Guy"},
        "sweaterNumber": 1,
        "position": "G",
        "shotsAgainst": 20,
        "saves": 18,
        "goalsAgainst": 2,
        "savePctg": 0.9,
        "toi": "59:30",
        "starter": True,
        "decision": "L",
    }

    def test_backup_with_explicit_zero_toi_is_excluded(self) -> None:
        backup_row = {
            "playerId": 1,
            "name": {"default": "Backup Guy"},
            "sweaterNumber": 30,
            "position": "G",
            "shotsAgainst": 0,
            "saves": 0,
            "goalsAgainst": 0,
            "savePctg": None,
            "toi": "00:00",
            "starter": False,
            "decision": None,
        }
        raw = _minimal_boxscore(det_goalie_rows=[backup_row, self.STARTER_ROW])
        doc = parse_boxscore(_fetched(raw), season="20262027", team="DET", fetched_at="now")
        assert [g.name for g in doc.goalies] == ["Starter Guy"]

    def test_backup_with_omitted_toi_is_excluded(self) -> None:
        # Some real responses omit `toi` for a non-participating backup
        # entirely rather than sending "00:00" -- parse_mmss_to_seconds
        # treats a missing value as None, which must be excluded the
        # same way a literal zero is.
        backup_row = {
            "playerId": 1,
            "name": {"default": "Backup Guy"},
            "sweaterNumber": 30,
            "position": "G",
            "shotsAgainst": 0,
            "saves": 0,
            "goalsAgainst": 0,
            "savePctg": None,
            "starter": False,
            "decision": None,
        }
        raw = _minimal_boxscore(det_goalie_rows=[backup_row, self.STARTER_ROW])
        doc = parse_boxscore(_fetched(raw), season="20262027", team="DET", fetched_at="now")
        assert [g.name for g in doc.goalies] == ["Starter Guy"]

    def test_a_relief_appearance_with_real_toi_is_kept(self) -> None:
        # A goalie who came in relief (not the starter, but genuinely
        # played some minutes) must NOT be filtered out -- only a true
        # zero-TOI non-participant should be.
        relief_row = {
            "playerId": 3,
            "name": {"default": "Relief Guy"},
            "sweaterNumber": 31,
            "position": "G",
            "shotsAgainst": 5,
            "saves": 4,
            "goalsAgainst": 1,
            "savePctg": 0.8,
            "toi": "05:00",
            "starter": False,
            "decision": None,
        }
        raw = _minimal_boxscore(det_goalie_rows=[self.STARTER_ROW, relief_row])
        doc = parse_boxscore(_fetched(raw), season="20262027", team="DET", fetched_at="now")
        assert {g.name for g in doc.goalies} == {"Starter Guy", "Relief Guy"}

    def test_both_goalies_participating_keeps_both(self) -> None:
        # Sanity check against the real trimmed fixture's own shape (a
        # starter pulled mid-game for a real relief appearance) -- not
        # every two-goalie game should lose a goalie.
        fetched = NHLFixtureSource(FIXTURE_DIR).get_boxscore(2026020521)
        doc = parse_boxscore(fetched, season="20262027", team="DET", fetched_at="now")
        assert len(doc.goalies) == 2
