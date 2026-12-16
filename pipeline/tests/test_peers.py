from __future__ import annotations

import json
from pathlib import Path

from wingdex_pipeline.peers import merge_skater_peers, parse_goalie_peers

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
        assert {p.player_id for p in peers} == {
            8481523, 8477429, 8482078, 8475279, 8481607
        }

    def test_toi_seconds_derived_from_per_game_times_games_played(self) -> None:
        dach = self._dach()
        # Real observed values: timeOnIcePerGame=731.3548, gamesPlayed=31.
        assert dach.toi_seconds == 22672

    def test_per_60_rates_computed_from_totals(self) -> None:
        dach = self._dach()
        assert dach.points_per_60 == 1.27
        assert dach.shots_per_60 == 3.493
        assert dach.hits_blocks_per_60 == 8.892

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
        assert peer.hits_blocks_per_60 is None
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
