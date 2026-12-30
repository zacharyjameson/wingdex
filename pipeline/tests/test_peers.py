from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from wingdex_pipeline.io_paths import goalie_peers_path, skater_peers_path
from wingdex_pipeline.peers import (
    league_peer_table_is_stale,
    merge_skater_peers,
    parse_goalie_peers,
    refresh_league_peers,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "nhl"


def _load(filename: str) -> dict:
    with (FIXTURE_DIR / filename).open("r", encoding="utf-8") as f:
        return json.load(f)


class TestMergeSkaterPeers:
    def _dach(self) -> object:
        summary = _load("skater_summary.json")["data"]
        realtime = _load("skater_realtime.json")["data"]
        peers = merge_skater_peers(summary, realtime, league="nhl")
        return next(p for p in peers if p.player_id == 8481523)

    def test_all_five_fixture_skaters_merge(self) -> None:
        summary = _load("skater_summary.json")["data"]
        realtime = _load("skater_realtime.json")["data"]
        peers = merge_skater_peers(summary, realtime, league="nhl")
        assert len(peers) == 5
        assert {p.player_id for p in peers} == {8481523, 8477429, 8482078, 8475279, 8481607}

    def test_toi_seconds_derived_from_per_game_times_games_played(self) -> None:
        dach = self._dach()
        # Real observed values: timeOnIcePerGame=731.3548, gamesPlayed=31.
        assert dach.toi_seconds == 22672

    def test_per_60_rates_computed_from_totals(self) -> None:
        dach = self._dach()
        assert dach.points_per_60 == 1.27
        assert dach.shots_per_60 == 3.493
        # Split into two separately-ranked activity stats (2026-12-17
        # change) -- each computed from its own raw total (real observed
        # values: hits=36, blockedShots=20) over the same toi_seconds
        # denominator as every other rate here, not the API's own
        # hitsPer60/blockedShotsPer60 fields.
        assert dach.hits_per_60 == 5.716
        assert dach.blocked_shots_per_60 == 3.176

    def test_takeaway_giveaway_diff_is_raw_signed_count(self) -> None:
        dach = self._dach()
        # Real observed values: takeaways=4, giveaways=18.
        assert dach.takeaway_giveaway_diff == -14
        assert dach.giveaways == 18
        assert dach.takeaways == 4

    def test_position_group_assigned_from_position_code(self) -> None:
        dach = self._dach()
        assert dach.position == "C"
        assert dach.position_group == "forward"

    def test_traded_player_keeps_multi_team_string_as_is(self) -> None:
        # Real observed quirk: Kirby Dach's teamAbbrevs is "MTL,DET" this
        # season (mid-season trade). We store it verbatim rather than
        # silently picking one team -- Phase 2 must decide explicitly how
        # to handle traded players, not have that decision buried here.
        dach = self._dach()
        assert dach.team == "MTL,DET"

    def test_player_missing_from_realtime_report_gets_null_activity_stats(self) -> None:
        summary = [
            {
                "playerId": 999,
                "skaterFullName": "No Realtime Player",
                "teamAbbrevs": "DET",
                "positionCode": "C",
                "gamesPlayed": 10,
                "timeOnIcePerGame": 600.0,
                "goals": 1,
                "assists": 1,
                "points": 2,
                "shots": 5,
                "faceoffWinPct": 0.5,
            }
        ]
        peers = merge_skater_peers(summary, realtime_rows=[], league="nhl")
        assert len(peers) == 1
        peer = peers[0]
        assert peer.hits is None
        assert peer.blocked_shots is None
        assert peer.giveaways is None
        assert peer.takeaways is None
        assert peer.hits_per_60 is None
        assert peer.blocked_shots_per_60 is None
        assert peer.takeaway_giveaway_diff is None
        # But production stats (which come from summary alone) still work.
        assert peer.points_per_60 is not None


class TestParseGoaliePeers:
    def test_all_three_fixture_goalies_parsed(self) -> None:
        rows = _load("goalie_summary.json")["data"]
        peers = parse_goalie_peers(rows)
        assert len(peers) == 3

    def test_toi_seconds_and_save_pct_passthrough(self) -> None:
        rows = _load("goalie_summary.json")["data"]
        peers = parse_goalie_peers(rows)
        markstrom = next(p for p in peers if p.player_id == 8474593)
        assert markstrom.toi_seconds == 69874
        assert markstrom.save_pct == 0.9038
        assert markstrom.shots_against == 499


class TestRefreshLeaguePeersFailsClosed:
    """The nightly job's "fail closed, keep the last good data" guarantee
    (see docs/ROADMAP.md "Nightly automation and deployment") depends on this
    property holding: if any of the three live fetches this function
    needs fails partway through, NEITHER peer file is written -- not a
    half-updated skater file with a stale goalie file, and not even a
    first-time write of whichever fetch happened to succeed. We found
    out the hard way (docs/DATA-SOURCES.md 1.9) that a live fetch can
    start failing with no warning; this test pins down that the
    resulting pipeline crash leaves data/ exactly as it was, rather than
    publishing anything partial.
    """

    class _PartiallyFailingSource:
        """Succeeds on the first two calls (skater/summary,
        skater/realtime), then raises on the third (goalie/summary) --
        mirrors the real incident, where an exception can land after
        some, but not all, of a run's fetches already succeeded.
        """

        def __init__(self, summary_rows: list[dict], realtime_rows: list[dict]) -> None:
            self._summary_rows = summary_rows
            self._realtime_rows = realtime_rows

        def get_skater_summary_rows(self, season: str) -> list[dict]:
            return self._summary_rows

        def get_skater_realtime_rows(self, season: str) -> list[dict]:
            return self._realtime_rows

        def get_goalie_summary_rows(self, season: str) -> list[dict]:
            raise RuntimeError("simulated upstream failure (e.g. a 400 from stats/rest)")

    def test_no_files_written_when_a_later_fetch_fails(self, tmp_data_dir: Path) -> None:
        source = self._PartiallyFailingSource(
            _load("skater_summary.json")["data"], _load("skater_realtime.json")["data"]
        )
        with pytest.raises(RuntimeError, match="simulated upstream failure"):
            refresh_league_peers(source, season="20262027")

        assert not skater_peers_path("nhl", "20262027").exists()
        assert not goalie_peers_path("nhl", "20262027").exists()

    def test_existing_last_good_files_are_untouched_on_failure(self, tmp_data_dir: Path) -> None:
        skater_path = skater_peers_path("nhl", "20262027")
        goalie_path = goalie_peers_path("nhl", "20262027")
        skater_path.parent.mkdir(parents=True, exist_ok=True)
        last_good_skater = {"league": "nhl", "season": "20262027", "players": [], "sentinel": "LAST_GOOD"}
        last_good_goalie = {"league": "nhl", "season": "20262027", "players": [], "sentinel": "LAST_GOOD"}
        skater_path.write_text(json.dumps(last_good_skater))
        goalie_path.write_text(json.dumps(last_good_goalie))

        source = self._PartiallyFailingSource(
            _load("skater_summary.json")["data"], _load("skater_realtime.json")["data"]
        )
        with pytest.raises(RuntimeError):
            refresh_league_peers(source, season="20262027")

        # A failed run must never touch -- let alone half-overwrite --
        # last night's good data. The site, reading whatever's on disk
        # (or on the planned `data` branch), keeps serving yesterday's
        # numbers rather than a corrupted or half-updated table.
        assert json.loads(skater_path.read_text()) == last_good_skater
        assert json.loads(goalie_path.read_text()) == last_good_goalie


class TestLeaguePeerTableIsStale:
    """Gate-staleness task (2026-12-30): forces a full pass even with no
    new tracked-team game, once the league-wide peer table has gone too
    long without a real refresh -- see peers.py's own docstring on this
    function for the full rationale (both NHL's and PWHL's nightly gate
    are entirely scoped to the tracked team's own schedule, which says
    nothing about the rest of the league).
    """

    def _write_peer_file(self, tmp_data_dir: Path, *, generated_at: str) -> None:
        path = skater_peers_path("nhl", "20262027")
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = {"league": "nhl", "season": "20262027", "generated_at": generated_at, "players": []}
        path.write_text(json.dumps(doc))

    def test_disabled_when_max_days_is_none(self, tmp_data_dir: Path) -> None:
        # No peer file at all, which would otherwise mean "maximally
        # stale" -- max_days=None must still return False, unconditionally.
        assert league_peer_table_is_stale("nhl", "20262027", max_days=None) is False

    def test_missing_peer_file_is_maximally_stale(self, tmp_data_dir: Path) -> None:
        assert league_peer_table_is_stale("nhl", "20262027", max_days=2) is True

    def test_fresh_file_is_not_stale(self, tmp_data_dir: Path) -> None:
        self._write_peer_file(tmp_data_dir, generated_at="2026-12-29T04:30:00+00:00")
        now = datetime(2026, 12, 30, 4, 30, tzinfo=UTC)
        assert league_peer_table_is_stale("nhl", "20262027", max_days=2, now=now) is False

    def test_exactly_at_the_boundary_is_stale(self, tmp_data_dir: Path) -> None:
        self._write_peer_file(tmp_data_dir, generated_at="2026-12-28T04:30:00+00:00")
        now = datetime(2026, 12, 30, 4, 30, tzinfo=UTC)
        assert league_peer_table_is_stale("nhl", "20262027", max_days=2, now=now) is True

    def test_well_past_the_boundary_is_stale(self, tmp_data_dir: Path) -> None:
        self._write_peer_file(tmp_data_dir, generated_at="2026-12-20T04:30:00+00:00")
        now = datetime(2026, 12, 30, 4, 30, tzinfo=UTC)
        assert league_peer_table_is_stale("nhl", "20262027", max_days=2, now=now) is True

    def test_naive_generated_at_is_treated_as_utc(self, tmp_data_dir: Path) -> None:
        # now_iso() always writes a tz-aware offset in real production
        # data, but this confirms the comparison doesn't crash on an
        # old/hand-written file missing one.
        self._write_peer_file(tmp_data_dir, generated_at="2026-12-29T04:30:00")
        now = datetime(2026, 12, 30, 4, 30, tzinfo=UTC)
        assert league_peer_table_is_stale("nhl", "20262027", max_days=2, now=now) is False
