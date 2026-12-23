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
    AggregatedDeployment,
    aggregate_games,
    build_player_deployment_block,
    build_team_lines,
    compute_team_lines_and_deployment,
    position_groups_and_display,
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
        shifts = _one_game_two_lines_no_overlap(1)
        agg = aggregate_games([shifts], min_strength_segment_seconds=0)
        # The fixture's players 10/11 are real defensemen (full-period
        # TOI, higher than either forward trio's 600s) -- without
        # position-group filtering they'd out-rank the forwards and get
        # greedily clustered into a "forward" line instead, which is
        # exactly the real bug this module's per-game filtering fixes.
        position_group_game = {(1, p): "forward" for p in (1, 2, 3, 4, 5, 6)} | {
            (1, p): "defense" for p in (10, 11)
        }
        forward_agg = aggregate_games(
            [shifts],
            min_strength_segment_seconds=0,
            position_group_by_player_game=position_group_game,
            group_filter="forward",
        )
        defense_agg = aggregate_games(
            [shifts],
            min_strength_segment_seconds=0,
            position_group_by_player_game=position_group_game,
            group_filter="defense",
        )
        lines = build_team_lines(forward_agg, defense_agg, agg)
        found = {frozenset(line) for line in lines.forward_lines}
        assert frozenset((1, 2, 3)) in found
        assert frozenset((4, 5, 6)) in found
        assert lines.defense_pairs == [[10, 11]]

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
        lines = build_team_lines(agg, agg, agg)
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
        lines = build_team_lines(agg, agg, agg)
        assert len(lines.pp_units) == 1
        assert set(lines.pp_units[0]) == {1, 2, 3, 4, 5}


class TestBuildPlayerDeploymentBlock:
    def test_returns_none_for_a_player_with_no_shift_data(self):
        agg = aggregate_games([_one_game_two_lines_no_overlap(1)], min_strength_segment_seconds=0)
        position_group = {p: "forward" for p in (1, 2, 3, 4, 5, 6)}
        lines = build_team_lines(agg, agg, agg)
        assert build_player_deployment_block(999, agg, lines, position_group_by_player=position_group) is None

    def test_real_block_carries_role_and_top_linemates(self):
        agg = aggregate_games([_one_game_two_lines_no_overlap(1)], min_strength_segment_seconds=0)
        position_group = {p: "forward" for p in (1, 2, 3, 4, 5, 6)}
        lines = build_team_lines(agg, agg, agg)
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
        lines = build_team_lines(agg, agg, agg)
        block = build_player_deployment_block(1, agg, lines, position_group_by_player=position_group)
        linemate_ids = {m["player_id"] for m in block["top_linemates_5v5"]}
        assert linemate_ids == {2, 3}
        assert 4 not in linemate_ids


class TestPerGamePositionFiltering:
    """The real Borgiel bug (2026-12-23, PWHL DET): a player who dresses
    as a defenseman in some games and a forward in another must not have
    her defense-game ice time counted toward the forward pool (or vice
    versa) just because a single scope-wide position label got applied
    to her whole aggregate. Player 7 here plays defense (paired with 8)
    in game 1, then forward (trio with 1,2) in game 2.
    """

    def _shifts_for_game(self, game_id: int) -> list[dict]:
        if game_id == 1:
            # Player 7 (defense this game) + partner 8, full period, 2
            # tracked vs 2 opponents -> ev.
            return [
                {**_shift(7, 0, 600, period=1), "game_id": game_id},
                {**_shift(8, 0, 600, period=1), "game_id": game_id},
                {**_shift(101, 0, 600, period=1, team="OPP", tracked=False), "game_id": game_id},
                {**_shift(102, 0, 600, period=1, team="OPP", tracked=False), "game_id": game_id},
            ]
        # Game 2: player 7 (forward this game) lines up with forwards 1, 2.
        return [
            {**_shift(7, 0, 600, period=1), "game_id": game_id},
            {**_shift(1, 0, 600, period=1), "game_id": game_id},
            {**_shift(2, 0, 600, period=1), "game_id": game_id},
            {**_shift(101, 0, 600, period=1, team="OPP", tracked=False), "game_id": game_id},
            {**_shift(102, 0, 600, period=1, team="OPP", tracked=False), "game_id": game_id},
            {**_shift(103, 0, 600, period=1, team="OPP", tracked=False), "game_id": game_id},
        ]

    def test_forward_pool_excludes_a_players_own_defense_game_ice_time(self):
        game1 = self._shifts_for_game(1)
        game2 = self._shifts_for_game(2)
        position_group_game = {
            (1, 7): "defense",
            (1, 8): "defense",
            (2, 7): "forward",
            (2, 1): "forward",
            (2, 2): "forward",
        }
        forward_agg = aggregate_games(
            [game1, game2],
            min_strength_segment_seconds=0,
            position_group_by_player_game=position_group_game,
            group_filter="forward",
        )
        # Player 7's forward-pool TOI must be ONLY game 2's 600s, not
        # 1200s (which is what summing both games blindly would give).
        assert forward_agg.own_seconds[7]["ev"] == 600
        # Player 8 (defense both appearances) never enters the forward
        # pool's own_seconds at all.
        assert 8 not in forward_agg.own_seconds

    def test_defense_pool_excludes_a_players_own_forward_game_ice_time(self):
        game1 = self._shifts_for_game(1)
        game2 = self._shifts_for_game(2)
        position_group_game = {
            (1, 7): "defense",
            (1, 8): "defense",
            (2, 7): "forward",
            (2, 1): "forward",
            (2, 2): "forward",
        }
        defense_agg = aggregate_games(
            [game1, game2],
            min_strength_segment_seconds=0,
            position_group_by_player_game=position_group_game,
            group_filter="defense",
        )
        assert defense_agg.own_seconds[7]["ev"] == 600
        assert 1 not in defense_agg.own_seconds
        assert 2 not in defense_agg.own_seconds


class TestPositionGroupsAndDisplayMajorityVote:
    """Covers the two other halves of the same bug-fix task: a player's
    DISPLAYED position/group is a majority vote across her own games
    (not last-game-wins), and same-abbreviation names get a jersey-
    number suffix so two players never render identically.
    """

    def _doc(self, game_id: int, skaters: list[dict]) -> dict:
        return {"game_id": game_id, "game_date": f"2026-12-{game_id:02d}", "skaters": skaters}

    def test_majority_vote_wins_over_a_single_outlier_game(self):
        # Player 7: defense in games 1 and 2, forward only in game 3 (the
        # most recent) -- majority vote must still say defense, not
        # silently flip to whatever the last game happened to show.
        docs = [
            self._doc(
                1,
                [
                    {
                        "player_id": 7,
                        "name": "C. Borgiel",
                        "position": "RD",
                        "position_group": "defense",
                        "sweater_number": 14,
                    }
                ],
            ),
            self._doc(
                2,
                [
                    {
                        "player_id": 7,
                        "name": "C. Borgiel",
                        "position": "RD",
                        "position_group": "defense",
                        "sweater_number": 14,
                    }
                ],
            ),
            self._doc(
                3,
                [
                    {
                        "player_id": 7,
                        "name": "C. Borgiel",
                        "position": "RW",
                        "position_group": "forward",
                        "sweater_number": 14,
                    }
                ],
            ),
        ]
        position_group_by_player, display_by_player, position_group_by_player_game = (
            position_groups_and_display(docs)
        )
        assert position_group_by_player[7] == "defense"
        assert display_by_player[7]["position"] == "RD"
        # But the real per-game truth still shows the one forward game.
        assert position_group_by_player_game[(3, 7)] == "forward"
        assert position_group_by_player_game[(1, 7)] == "defense"

    def test_a_true_tie_falls_back_to_the_most_recent_game(self):
        docs = [
            self._doc(
                1,
                [
                    {
                        "player_id": 7,
                        "name": "C. Borgiel",
                        "position": "RD",
                        "position_group": "defense",
                        "sweater_number": 14,
                    }
                ],
            ),
            self._doc(
                2,
                [
                    {
                        "player_id": 7,
                        "name": "C. Borgiel",
                        "position": "RW",
                        "position_group": "forward",
                        "sweater_number": 14,
                    }
                ],
            ),
        ]
        position_group_by_player, _, _ = position_groups_and_display(docs)
        assert position_group_by_player[7] == "forward"

    def test_colliding_abbreviated_names_get_a_jersey_number_suffix(self):
        docs = [
            self._doc(
                1,
                [
                    {
                        "player_id": 42,
                        "name": "A. Johansson",
                        "position": "RD",
                        "position_group": "defense",
                        "sweater_number": 42,
                    },
                    {
                        "player_id": 20,
                        "name": "A. Johansson",
                        "position": "LD",
                        "position_group": "defense",
                        "sweater_number": 20,
                    },
                    {
                        "player_id": 9,
                        "name": "L. Raymond",
                        "position": "LW",
                        "position_group": "forward",
                        "sweater_number": 23,
                    },
                ],
            )
        ]
        _, display_by_player, _ = position_groups_and_display(docs)
        assert display_by_player[42]["name"] == "A. Johansson (#42)"
        assert display_by_player[20]["name"] == "A. Johansson (#20)"
        # A non-colliding name is left exactly as-is.
        assert display_by_player[9]["name"] == "L. Raymond"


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

    def test_last_n_is_none_when_not_strictly_more_games_than_the_window(self, tmp_data_dir: Path) -> None:
        # Only 3 shift-having games exist and window_games == 3: last_n
        # would be identical to season (not a genuine subset), so it
        # must stay None rather than duplicate season under a different
        # label.
        self._setup(tmp_data_dir)
        result = compute_team_lines_and_deployment(
            "nhl", "DET", min_strength_segment_seconds=0, window_games=3
        )
        assert result.team_lines_document["last_n"] is None


def _agg(own_seconds, shift_counts, *, games=1, game_ids=None):
    return AggregatedDeployment(
        own_seconds=own_seconds,
        overlap_5v5={},
        overlap_pp={},
        overlap_pk={},
        shift_counts=shift_counts,
        games_included=games,
        game_ids_included=game_ids or [1],
    )


class TestSpecialTeamsRank:
    def test_ranks_pp_time_within_same_position_group_only(self):
        # Forwards 1/2/3 have descending PP seconds; defenseman 9 has
        # MORE PP time than any forward, but must never affect the
        # forwards' own ranks (position groups never mixed).
        own = {
            1: {"ev": 0, "pp": 300, "pk": 0},
            2: {"ev": 0, "pp": 200, "pk": 0},
            3: {"ev": 0, "pp": 100, "pk": 0},
            9: {"ev": 0, "pp": 900, "pk": 0},
        }
        agg = _agg(own, {p: (0, 0) for p in own})
        groups = {1: "forward", 2: "forward", 3: "forward", 9: "defense"}
        block = build_player_deployment_block(
            2, agg, build_team_lines(agg, agg, agg), position_group_by_player=groups
        )
        rank = block["special_teams_rank"]
        assert rank["status"] == "ok"
        assert rank["pp_rank"] == 2
        assert rank["pp_group_size"] == 3
        assert rank["pk_rank"] is None
        assert rank["pk_group_size"] is None

    def test_not_applicable_when_player_has_no_special_teams_time_at_all(self):
        own = {1: {"ev": 600, "pp": 0, "pk": 0}, 2: {"ev": 600, "pp": 50, "pk": 0}}
        agg = _agg(own, {p: (0, 0) for p in own})
        groups = {1: "forward", 2: "forward"}
        block = build_player_deployment_block(
            1, agg, build_team_lines(agg, agg, agg), position_group_by_player=groups
        )
        rank = block["special_teams_rank"]
        assert rank["status"] == "not_applicable"
        assert rank["pp_rank"] is None
        assert rank["pk_rank"] is None


class TestShiftLengthVsGroup:
    def test_labels_longer_shorter_and_typical_against_group_average(self):
        # Group pooled average: (100*10 + 50*10) / 20 = 75s/shift.
        own = {1: {"ev": 0, "pp": 0, "pk": 0}, 2: {"ev": 0, "pp": 0, "pk": 0}}
        shift_counts = {1: (10, 1000), 2: (10, 500)}
        agg = _agg(own, shift_counts)
        groups = {1: "forward", 2: "forward"}
        lines = build_team_lines(agg, agg, agg)
        longer = build_player_deployment_block(1, agg, lines, position_group_by_player=groups)[
            "shift_length_vs_group"
        ]
        shorter = build_player_deployment_block(2, agg, lines, position_group_by_player=groups)[
            "shift_length_vs_group"
        ]
        assert longer["status"] == "ok"
        assert longer["avg_shift_seconds"] == 100.0
        assert longer["group_avg_shift_seconds"] == 75.0
        assert longer["label"] == "longer"
        assert shorter["label"] == "shorter"

    def test_typical_when_within_threshold_of_group_average(self):
        # Both players average exactly 75s/shift -- diff is 0, well
        # under the +-5s threshold.
        own = {1: {"ev": 0, "pp": 0, "pk": 0}, 2: {"ev": 0, "pp": 0, "pk": 0}}
        shift_counts = {1: (10, 750), 2: (10, 750)}
        agg = _agg(own, shift_counts)
        groups = {1: "forward", 2: "forward"}
        lines = build_team_lines(agg, agg, agg)
        block = build_player_deployment_block(1, agg, lines, position_group_by_player=groups)
        assert block["shift_length_vs_group"]["status"] == "ok"
        assert block["shift_length_vs_group"]["label"] == "typical"

    def test_insufficient_data_when_player_has_no_shifts(self):
        own = {1: {"ev": 0, "pp": 0, "pk": 0}}
        agg = _agg(own, {1: (0, 0)})
        groups = {1: "forward"}
        block = build_player_deployment_block(
            1, agg, build_team_lines(agg, agg, agg), position_group_by_player=groups
        )
        assert block["shift_length_vs_group"]["status"] == "insufficient_data"
        assert block["shift_length_vs_group"]["avg_shift_seconds"] is None
