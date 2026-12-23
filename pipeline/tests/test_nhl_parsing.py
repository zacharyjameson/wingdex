from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from wingdex_pipeline.sources.nhl import (
    FetchedBoxscore,
    FetchedShiftChart,
    HtmlShiftReportParseError,
    NHLFixtureSource,
    build_shift_intervals_from_html,
    list_finished_games,
    parse_boxscore,
    parse_html_shift_report,
    parse_shift_chart_rows,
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


def _minimal_boxscore(
    *, det_goalie_rows: list[dict], det_forward_rows: list[dict] | None = None
) -> dict:
    """The smallest raw boxscore shape parse_boxscore needs, with DET as
    the home team and a caller-supplied set of raw goalie (and,
    optionally, forward) rows."""
    return {
        "id": 1,
        "gameDate": "2026-12-01",
        "awayTeam": {"abbrev": "FLA"},
        "homeTeam": {"abbrev": "DET"},
        "playerByGameStats": {
            "homeTeam": {
                "forwards": det_forward_rows or [],
                "defense": [],
                "goalies": det_goalie_rows,
            },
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

    def test_a_goalie_with_real_toi_and_zero_shots_faced_is_kept(self) -> None:
        # Same distinction as the skater case: the ONLY exclusion
        # criterion is toi_seconds == 0, never "every stat is zero." A
        # goalie can genuinely play real minutes (e.g. a brief relief
        # appearance) and face zero shots against in that span -- that's
        # a real appearance, not a phantom non-participant, and must not
        # be dropped just because shots_against/saves/goals_against all
        # happen to be zero.
        untested_relief_row = {
            "playerId": 4,
            "name": {"default": "Untested Guy"},
            "sweaterNumber": 32,
            "position": "G",
            "shotsAgainst": 0,
            "saves": 0,
            "goalsAgainst": 0,
            "savePctg": None,
            "toi": "01:30",
            "starter": False,
            "decision": None,
        }
        raw = _minimal_boxscore(det_goalie_rows=[self.STARTER_ROW, untested_relief_row])
        doc = parse_boxscore(_fetched(raw), season="20262027", team="DET", fetched_at="now")
        assert {g.name for g in doc.goalies} == {"Starter Guy", "Untested Guy"}


class TestNonParticipatingSkaterExcluded:
    """Defensive, NOT a confirmed live quirk like the goalie class above
    -- checked every fixture boxscore and all 594 real DET skater-game
    rows ingested live during the owner's Phase 2b review and found zero
    skaters with a zero/omitted toi. This class proves the same filter
    is applied anyway (for symmetry and robustness against, e.g., an
    in-game injury before a player's first shift), and that it does NOT
    drop a skater who genuinely played, however briefly.
    """

    PLAYING_ROW = {
        "playerId": 10,
        "name": {"default": "Playing Guy"},
        "sweaterNumber": 9,
        "position": "C",
        "goals": 0,
        "assists": 1,
        "points": 1,
        "plusMinus": 0,
        "pim": 0,
        "sog": 2,
        "hits": 1,
        "blockedShots": 0,
        "giveaways": 0,
        "takeaways": 0,
        "faceoffWinningPctg": 0.5,
        "toi": "15:00",
        "shifts": 18,
    }

    def test_skater_with_explicit_zero_toi_is_excluded(self) -> None:
        scratched_row = {
            **self.PLAYING_ROW,
            "playerId": 11,
            "name": {"default": "Scratched Guy"},
            "goals": 0,
            "assists": 0,
            "points": 0,
            "sog": 0,
            "hits": 0,
            "toi": "00:00",
        }
        raw = _minimal_boxscore(
            det_goalie_rows=[], det_forward_rows=[scratched_row, self.PLAYING_ROW]
        )
        doc = parse_boxscore(_fetched(raw), season="20262027", team="DET", fetched_at="now")
        assert [s.name for s in doc.skaters] == ["Playing Guy"]

    def test_skater_with_omitted_toi_is_excluded(self) -> None:
        scratched_row = {
            **self.PLAYING_ROW,
            "playerId": 11,
            "name": {"default": "Scratched Guy"},
            "goals": 0,
            "assists": 0,
            "points": 0,
            "sog": 0,
            "hits": 0,
        }
        del scratched_row["toi"]
        raw = _minimal_boxscore(
            det_goalie_rows=[], det_forward_rows=[scratched_row, self.PLAYING_ROW]
        )
        doc = parse_boxscore(_fetched(raw), season="20262027", team="DET", fetched_at="now")
        assert [s.name for s in doc.skaters] == ["Playing Guy"]

    def test_a_brief_real_shift_is_kept(self) -> None:
        brief_row = {
            **self.PLAYING_ROW,
            "playerId": 12,
            "name": {"default": "Brief Guy"},
            "toi": "00:20",
        }
        raw = _minimal_boxscore(det_goalie_rows=[], det_forward_rows=[brief_row, self.PLAYING_ROW])
        doc = parse_boxscore(_fetched(raw), season="20262027", team="DET", fetched_at="now")
        assert {s.name for s in doc.skaters} == {"Playing Guy", "Brief Guy"}

    def test_real_fixture_skater_count_is_unaffected(self) -> None:
        # Sanity check against the real trimmed fixture -- every skater
        # in it genuinely played, so none should be dropped.
        fetched = NHLFixtureSource(FIXTURE_DIR).get_boxscore(2026020521)
        doc = parse_boxscore(fetched, season="20262027", team="DET", fetched_at="now")
        assert len(doc.skaters) > 0
        assert all(s.toi_seconds for s in doc.skaters)

    def test_a_real_player_with_all_zero_counting_stats_is_kept(self) -> None:
        # The exact distinction the owner's Phase 2b review called out:
        # the ONLY exclusion criterion is toi_seconds == 0 (did not
        # play), never "every counting stat happens to be zero." A
        # fourth-liner can genuinely log a quiet 12-minute shift with no
        # goals, assists, points, shots, hits, blocks, giveaways, or
        # takeaways at all -- that's a real, valid game, and dropping it
        # would silently (and wrongly) shrink his games-played and
        # rolling-window counts exactly like the real bug this filter
        # fixes, just triggered by the opposite condition.
        quiet_but_played_row = {
            "playerId": 13,
            "name": {"default": "Quiet Guy"},
            "sweaterNumber": 44,
            "position": "D",
            "goals": 0,
            "assists": 0,
            "points": 0,
            "plusMinus": 0,
            "pim": 0,
            "sog": 0,
            "hits": 0,
            "blockedShots": 0,
            "giveaways": 0,
            "takeaways": 0,
            "faceoffWinningPctg": 0.0,
            "toi": "12:00",
            "shifts": 14,
        }
        raw = _minimal_boxscore(
            det_goalie_rows=[], det_forward_rows=[quiet_but_played_row, self.PLAYING_ROW]
        )
        doc = parse_boxscore(_fetched(raw), season="20262027", team="DET", fetched_at="now")
        assert {s.name for s in doc.skaters} == {"Playing Guy", "Quiet Guy"}
        quiet = next(s for s in doc.skaters if s.name == "Quiet Guy")
        assert quiet.toi_seconds == 12 * 60
        assert quiet.points == 0
        assert quiet.shots_on_goal == 0
        assert quiet.hits == 0


def _load_html(filename: str) -> str:
    with (FIXTURE_DIR / filename).open("r", encoding="utf-8") as f:
        return f.read()


class TestParseShiftChartRows:
    def test_real_fixture_filters_goal_markers_and_resolves_team_tracking(self) -> None:
        raw = _load("shiftchart_2026020367.json")
        fetched = FetchedShiftChart(rows=raw["data"], raw_bytes=b"{}", source_endpoint="x")
        intervals = parse_shift_chart_rows(fetched, tracked_team="DET", exclude_player_ids=set())
        # Every kept row is a real 517 shift, never a 505 goal marker
        # (which has no startTime/endTime and would blow up parsing).
        assert all(i.duration_seconds >= 0 for i in intervals)
        det_intervals = [i for i in intervals if i.team == "DET"]
        nyi_intervals = [i for i in intervals if i.team == "NYI"]
        assert det_intervals, "expected real DET shifts in the fixture"
        assert nyi_intervals, "expected real NYI shifts in the fixture"
        assert all(i.is_tracked_team for i in det_intervals)
        assert all(not i.is_tracked_team for i in nyi_intervals)
        # Real reconciliation case from docs/DATA-SOURCES.md 1.10.1:
        # Andrew Copp (playerId 8477429) logged 1211s this game.
        copp_seconds = sum(i.duration_seconds for i in intervals if i.player_id == 8477429)
        assert copp_seconds == 1211

    def test_excluded_player_ids_are_dropped(self) -> None:
        raw = _load("shiftchart_2026020367.json")
        fetched = FetchedShiftChart(rows=raw["data"], raw_bytes=b"{}", source_endpoint="x")
        # 8476434 is Gibson, DET's goalie -- excluding it must remove all
        # of his rows and no one else's.
        intervals = parse_shift_chart_rows(
            fetched, tracked_team="DET", exclude_player_ids={8476434}
        )
        assert all(i.player_id != 8476434 for i in intervals)
        assert any(i.player_id == 8477429 for i in intervals)

    def test_empty_rows_means_not_yet_published(self) -> None:
        fetched = FetchedShiftChart(rows=[], raw_bytes=b"{}", source_endpoint="x")
        intervals = parse_shift_chart_rows(fetched, tracked_team="DET", exclude_player_ids=set())
        assert intervals == []


class TestParseHtmlShiftReport:
    def test_real_fixture_reconciles_exactly_to_known_boxscore_toi(self) -> None:
        # Ben Chiarot, game 2026020417 (Nov 28): confirmed live
        # (docs/DATA-SOURCES.md's HTML-report follow-up probe) at 28
        # shifts, 1478s, matching the real boxscore exactly.
        html = _load_html("shiftreport_TH_2026020417.html")
        rows = parse_html_shift_report(html)
        chiarot = [r for r in rows if r["last_name"] == "CHIAROT"]
        assert len(chiarot) == 28
        assert sum(r["duration_seconds"] for r in chiarot) == 1478

    def test_period_local_seconds_reset_each_period(self) -> None:
        html = _load_html("shiftreport_TH_2026020417.html")
        rows = parse_html_shift_report(html)
        chiarot = [r for r in rows if r["last_name"] == "CHIAROT"]
        periods = {r["period"] for r in chiarot}
        assert periods == {1, 2, 3}
        first_shift = chiarot[0]
        assert first_shift["period"] == 1
        assert first_shift["start_seconds"] == 0

    def test_visitor_report_also_parses_real_goalie(self) -> None:
        html = _load_html("shiftreport_TV_2026020417.html")
        rows = parse_html_shift_report(html)
        annunen = [r for r in rows if r["last_name"] == "ANNUNEN"]
        assert len(annunen) == 3
        assert sum(r["duration_seconds"] for r in annunen) == 3600

    def test_no_player_tables_raises(self) -> None:
        with pytest.raises(HtmlShiftReportParseError):
            parse_html_shift_report("<html><body>nothing here</body></html>")

    def test_malformed_shift_row_raises_instead_of_guessing(self) -> None:
        bad_html = """
        <html><body>
        <td>8 CHIAROT, BEN</td>
        <td>Shift #</td><td>Per</td><td>Start</td><td>End</td><td>Dur</td><td>Event</td>
        <td>1</td><td>1</td><td>NOT_A_TIME / 20:00</td><td>0:33 / 19:27</td><td>00:33</td><td>&nbsp;</td>
        </body></html>
        """
        with pytest.raises(HtmlShiftReportParseError):
            parse_html_shift_report(bad_html)


class TestBuildShiftIntervalsFromHtml:
    def test_tracked_side_resolves_real_player_ids_and_excludes_goalie(self) -> None:
        html = _load_html("shiftreport_TH_2026020417.html")
        tracked_rows = parse_html_shift_report(html)
        intervals = build_shift_intervals_from_html(
            game_id=2026020417,
            tracked_rows=tracked_rows,
            opponent_rows=[],
            tracked_team="DET",
            opponent_team="NSH",
            tracked_player_id_by_jersey={8: 8477429, 36: 8476434},
            tracked_exclude_player_ids={8476434},
        )
        assert all(i.player_id != 8476434 for i in intervals)
        chiarot_intervals = [i for i in intervals if i.player_id == 8477429]
        assert sum(i.duration_seconds for i in chiarot_intervals) == 1478
        assert all(i.is_tracked_team for i in intervals)

    def test_opponent_side_excludes_goalie_by_pattern_and_has_no_player_id(self) -> None:
        html = _load_html("shiftreport_TV_2026020417.html")
        opponent_rows = parse_html_shift_report(html)
        intervals = build_shift_intervals_from_html(
            game_id=2026020417,
            tracked_rows=[],
            opponent_rows=opponent_rows,
            tracked_team="DET",
            opponent_team="NSH",
            tracked_player_id_by_jersey={},
            tracked_exclude_player_ids=set(),
        )
        assert all(i.player_id is None for i in intervals)
        assert all(not i.is_tracked_team for i in intervals)
        # Annunen (the real goalie in this fixture) must be excluded by
        # the shift-pattern heuristic, not present as a jersey-29 entry.
        assert all(i.jersey_number != 29 for i in intervals)
        assert any(i.jersey_number == 2 for i in intervals)  # Wilsby, a real skater, kept

    def test_unresolvable_tracked_jersey_is_skipped_not_crashed(self) -> None:
        html = _load_html("shiftreport_TH_2026020417.html")
        tracked_rows = parse_html_shift_report(html)
        intervals = build_shift_intervals_from_html(
            game_id=2026020417,
            tracked_rows=tracked_rows,
            opponent_rows=[],
            tracked_team="DET",
            opponent_team="NSH",
            tracked_player_id_by_jersey={},  # no roster at all
            tracked_exclude_player_ids=set(),
        )
        assert intervals == []
