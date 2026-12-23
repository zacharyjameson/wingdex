"""Unit tests for metrics/lines.py. Entirely synthetic shift-interval
dicts (the plain-dict shape a GameShiftsDocument serializes to), zero
network -- this module only ever aggregates already-ingested shift
documents, it makes no calls of its own.
"""

import json
from pathlib import Path

from wingdex_pipeline.io_paths import game_file_path, shifts_file_path
from wingdex_pipeline.metrics.deployment import MIN_5V5_TOI_SECONDS_FOR_LINE_ELIGIBILITY
from wingdex_pipeline.metrics.lines import (
    MIN_PP_TOI_SECONDS_FOR_UNIT_ELIGIBILITY,
    aggregate_games,
    build_player_deployment_block,
    build_team_lines,
    compute_team_lines_and_deployment,
    shift_interval_from_dict,
)


def _shift(player_id, start, end, *, period=1, team="DET", tracked=True):
    return {
        "game_id": 1,
        "period": period,
        "team": team,
        "is_tracked_team": tracked,
        "player_id": player_id,
        "jersey_number": None,
        "start_seconds": start,
        "end_seconds": end,
        "duration_seconds": end - start,
    }


def _one_game_two_lines_no_overlap(game_id):
    """6 tracked forwards, two trios that each play a full even-strength
    period but never share the ice with the other trio (classic "equal
    TOI, never together" scenario), plus 2 tracked defensemen on the
    whole period (so the tracked team always has 5 skaters on, matching
    5 constant opponents, keeping every segment ev throughout).
    """
    shifts = []
    for p in (1, 2, 3):
        shifts.append({**_shift(p, 0, 600), "game_id": game_id})
    for p in (4, 5, 6):
        shifts.append({**_shift(p, 600, 1200), "game_id": game_id})
    for p in (10, 11):
        shifts.append({**_shift(p, 0, 1200), "game_id": game_id})
    for p in (101, 102, 103, 104, 105):
        shifts.append({**_shift(p, 0, 1200, team="OPP", tracked=False), "game_id": game_id})
    return shifts


class TestShiftIntervalFromDict:
    def test_round_trips_every_field(self):
        d = _shift(7, 10, 40)
        interval = shift_interval_from_dict(d)
        assert interval.player_id == 7
        assert interval.start_seconds == 10
        assert interval.end_seconds == 40
        assert interval.duration_seconds == 30
        assert interval.is_tracked_team is True


class TestAggregateGames:
    def test_sums_own_seconds_and_overlap_across_games(self):
        game1 = _one_game_two_lines_no_overlap(1)
        game2 = _one_game_two_lines_no_overlap(2)
        agg = aggregate_games([game1, game2], min_strength_segment_seconds=0)
        assert agg.games_included == 2
        assert agg.game_ids_included == [1, 2]
        # Player 1 played the first 600s of ev in both games -> 1200s.
        assert agg.own_seconds[1]["ev"] == 1200
        # Players 1-3 shared the ice with each other, never with 4-6.
        assert agg.overlap_5v5[frozenset((1, 2))] == 1200
        assert frozenset((1, 4)) not in agg.overlap_5v5

    def test_games_with_no_shifts_are_skipped_cleanly(self):
        agg = aggregate_games([[], _one_game_two_lines_no_overlap(1)], min_strength_segment_seconds=0)
        assert agg.games_included == 1
        assert agg.game_ids_included == [1]


class TestBuildTeamLines:
    def test_rotating_lines_with_equal_toi_never_sharing_ice_are_separated(self):
        agg = aggregate_games(
            [_one_game_two_lines_no_overlap(1)], min_strength_segment_seconds=0
        )
        position_group = {p: "forward" for p in (1, 2, 3, 4, 5, 6)}
        lines = build_team_lines(agg, position_group)
        found = {frozenset(line) for line in lines.forward_lines}
        assert frozenset((1, 2, 3)) in found
        assert frozenset((4, 5, 6)) in found

    def test_players_below_eligibility_floor_are_excluded(self):
        full_toi = MIN_5V5_TOI_SECONDS_FOR_LINE_ELIGIBILITY + 10
        shifts = [
            {**_shift(1, 0, full_toi), "game_id": 1},
            {**_shift(2, 0, full_toi), "game_id": 1},
            {**_shift(3, 0, full_toi), "game_id": 1},
            # Player 4 barely plays -- a one-game call-up cameo, must not
            # force a manufactured short/4th line.
            {**_shift(4, 0, 5), "game_id": 1},
            {**_shift(101, 0, full_toi, team="OPP", tracked=False), "game_id": 1},
            {**_shift(102, 0, full_toi, team="OPP", tracked=False), "game_id": 1},
            {**_shift(103, 0, full_toi, team="OPP", tracked=False), "game_id": 1},
        ]
        agg = aggregate_games([shifts], min_strength_segment_seconds=0)
        position_group = {p: "forward" for p in (1, 2, 3, 4)}
        lines = build_team_lines(agg, position_group)
        assert len(lines.forward_lines) == 1
        assert set(lines.forward_lines[0]) == {1, 2, 3}

    def test_pp_units_use_a_lower_eligibility_floor_than_5v5_lines(self):
        shifts = [
            _shift(1, 0, MIN_PP_TOI_SECONDS_FOR_UNIT_ELIGIBILITY + 5),
            _shift(2, 0, MIN_PP_TOI_SECONDS_FOR_UNIT_ELIGIBILITY + 5),
            _shift(3, 0, MIN_PP_TOI_SECONDS_FOR_UNIT_ELIGIBILITY + 5),
            _shift(4, 0, MIN_PP_TOI_SECONDS_FOR_UNIT_ELIGIBILITY + 5),
            _shift(5, 0, MIN_PP_TOI_SECONDS_FOR_UNIT_ELIGIBILITY + 5),
            _shift(101, 0, MIN_PP_TOI_SECONDS_FOR_UNIT_ELIGIBILITY + 5, team="OPP", tracked=False),
            _shift(102, 0, MIN_PP_TOI_SECONDS_FOR_UNIT_ELIGIBILITY + 5, team="OPP", tracked=False),
            _shift(103, 0, MIN_PP_TOI_SECONDS_FOR_UNIT_ELIGIBILITY + 5, team="OPP", tracked=False),
            _shift(104, 0, MIN_PP_TOI_SECONDS_FOR_UNIT_ELIGIBILITY + 5, team="OPP", tracked=False),
        ]
        # 5 tracked skaters vs 4 opponents -> tracked team on the PP the
        # whole time (pp state from the tracked team's perspective).
        agg = aggregate_games([shifts], min_strength_segment_seconds=0)
        position_group = {1: "forward", 2: "forward", 3: "forward", 4: "defense", 5: "defense"}
        lines = build_team_lines(agg, position_group)
        assert len(lines.pp_units) == 1
        assert set(lines.pp_units[0]) == {1, 2, 3, 4, 5}


class TestBuildPlayerDeploymentBlock:
    def test_returns_none_for_a_player_with_no_shift_data(self):
        agg = aggregate_games([_one_game_two_lines_no_overlap(1)], min_strength_segment_seconds=0)
        position_group = {p: "forward" for p in (1, 2, 3, 4, 5, 6)}
        lines = build_team_lines(agg, position_group)
        assert build_player_deployment_block(999, agg, lines, position_group_by_player=position_group) is None

    def test_real_block_carries_role_and_top_linemates(self):
        agg = aggregate_games([_one_game_two_lines_no_overlap(1)], min_strength_segment_seconds=0)
        position_group = {p: "forward" for p in (1, 2, 3, 4, 5, 6)}
        lines = build_team_lines(agg, position_group)
        block = build_player_deployment_block(1, agg, lines, position_group_by_player=position_group)
        assert block["role"] in ("L1", "L2")
        assert block["toi_ev_seconds"] == 600
        assert block["games_with_shift_data"] == 1
        linemate_ids = {m["player_id"] for m in block["top_linemates_5v5"]}
        assert {2, 3}.issubset(linemate_ids)

    def test_a_defenseman_never_appears_in_a_forwards_linemates(self):
        """The real bug this fixes: a forward's top linemates could
        include a defenseman he happened to share a lot of 5v5 ice with
        (e.g. Seider showing up in Raymond's real linemates) because the
        overlap map going into top_linemates wasn't position-filtered.
        Here defenseman 4 shares MORE ice with forward 1 (600s, period
        1) than either forward 2 or 3 does (300s each, period 2) -- if
        the fix didn't work, 4 would rank #1 in forward 1's linemates.
        """
        shifts = [
            # Period 1: forward 1 + defenseman 4, vs 2 opponents -> ev.
            _shift(1, 0, 600, period=1),
            _shift(4, 0, 600, period=1),
            _shift(101, 0, 600, period=1, team="OPP", tracked=False),
            _shift(102, 0, 600, period=1, team="OPP", tracked=False),
            # Period 2: forwards 1, 2, 3 together, vs 3 opponents -> ev.
            _shift(1, 0, 300, period=2),
            _shift(2, 0, 300, period=2),
            _shift(3, 0, 300, period=2),
            _shift(103, 0, 300, period=2, team="OPP", tracked=False),
            _shift(104, 0, 300, period=2, team="OPP", tracked=False),
            _shift(105, 0, 300, period=2, team="OPP", tracked=False),
        ]
        agg = aggregate_games([shifts], min_strength_segment_seconds=0)
        # Sanity check the raw (unfiltered) overlap really does have the
        # defenseman out-sharing both forwards -- otherwise this test
        # wouldn't actually exercise the bug at all.
        assert agg.overlap_5v5[frozenset((1, 4))] == 600
        assert agg.overlap_5v5[frozenset((1, 2))] == 300
        assert agg.overlap_5v5[frozenset((1, 3))] == 300

        position_group = {1: "forward", 2: "forward", 3: "forward", 4: "defense"}
        lines = build_team_lines(agg, position_group)
        block = build_player_deployment_block(1, agg, lines, position_group_by_player=position_group)
        linemate_ids = {m["player_id"] for m in block["top_linemates_5v5"]}
        assert linemate_ids == {2, 3}
        assert 4 not in linemate_ids


def _write_game(tmp_data_dir: Path, *, game_id: int, game_date: str) -> None:
    path = game_file_path("nhl", "DET", game_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    skaters = [
        {"player_id": p, "name": f"Player {p}", "position": "C", "position_group": "forward"}
        for p in (1, 2, 3)
    ]
    with path.open("w", encoding="utf-8") as f:
        json.dump({"game_id": game_id, "game_date": game_date, "skaters": skaters}, f)


def _write_shifts(tmp_data_dir: Path, *, game_id: int) -> None:
    path = shifts_file_path("nhl", "DET", game_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    shifts = [{**_shift(p, 0, 600), "game_id": game_id} for p in (1, 2, 3)] + [
        {**_shift(p, 0, 600, team="OPP", tracked=False), "game_id": game_id} for p in (101, 102, 103)
    ]
    with path.open("w", encoding="utf-8") as f:
        json.dump({"shifts": shifts}, f)


class TestComputeTeamLinesAndDeploymentLastN:
    """Requirement fix (2026-12-23): 'last N games' must mean the last N
    games THAT HAVE shift data, not an all-or-nothing check against the
    full schedule. Five games played (ids 1-5, Dec 1-5); shift data
    exists for games 1, 3, 4 only -- notably NOT for game 5, the team's
    most recently played game (a real NHL-style coverage-lag scenario),
    and NOT for game 2 (a scattered gap in the middle, also realistic).
    """

    def _setup(self, tmp_data_dir: Path) -> None:
        for i in range(1, 6):
            _write_game(tmp_data_dir, game_id=i, game_date=f"2026-12-0{i}")
        for i in (1, 3, 4):
            _write_shifts(tmp_data_dir, game_id=i)

    def test_last_n_builds_from_most_recent_shift_having_games_not_full_schedule(
        self, tmp_data_dir: Path
    ) -> None:
        self._setup(tmp_data_dir)
        result = compute_team_lines_and_deployment(
            "nhl", "DET", min_strength_segment_seconds=0, window_games=2
        )
        doc = result.team_lines_document
        # OLD (buggy) behavior: the last 2 games BY SCHEDULE are 4 and 5;
        # game 5 has no shift data, so last_n would have been None even
        # though games 3 and 4 (both real, both recent) exist. NEW
        # behavior: last_n is built from the last 2 games WITH shift
        # data, games 3 and 4.
        assert doc["last_n"] is not None
        assert doc["last_n"]["since_date"] == "2026-12-03"
        assert doc["last_n"]["through_date"] == "2026-12-04"
        assert doc["last_n"]["games_with_shift_data"] == 2

    def test_latest_game_date_reflects_the_real_schedule_even_without_shift_data(
        self, tmp_data_dir: Path
    ) -> None:
        self._setup(tmp_data_dir)
        result = compute_team_lines_and_deployment(
            "nhl", "DET", min_strength_segment_seconds=0, window_games=2
        )
        doc = result.team_lines_document
        # Game 5 was really played (Dec 5) but has no shift data -- the
        # most recent shift-having window (last_n, through Dec 4) is
        # honestly a game behind the team's real schedule, and the site
        # needs latest_game_date to say so.
        assert doc["latest_game_date"] == "2026-12-05"
        assert doc["last_n"]["through_date"] < doc["latest_game_date"]

    def test_season_scope_carries_its_own_since_date(self, tmp_data_dir: Path) -> None:
        self._setup(tmp_data_dir)
        result = compute_team_lines_and_deployment(
            "nhl", "DET", min_strength_segment_seconds=0, window_games=2
        )
        season = result.team_lines_document["season"]
        assert season["since_date"] == "2026-12-01"
        assert season["through_date"] == "2026-12-04"
        assert season["games_with_shift_data"] == 3

    def test_last_n_is_none_when_not_strictly_more_games_than_the_window(
        self, tmp_data_dir: Path
    ) -> None:
        # Only 3 shift-having games exist and window_games == 3: last_n
        # would be identical to season (not a genuine subset), so it
        # must stay None rather than duplicate season under a different
        # label.
        self._setup(tmp_data_dir)
        result = compute_team_lines_and_deployment(
            "nhl", "DET", min_strength_segment_seconds=0, window_games=3
        )
        assert result.team_lines_document["last_n"] is None
