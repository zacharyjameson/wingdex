from __future__ import annotations

from wingdex_pipeline.metrics.streaks import (
    compute_point_streaks,
    not_applicable_streaks,
    streak_on_fire_qualifies,
)


def _games(points: list[int]) -> list[dict]:
    """Synthetic own_games: one row per entry in `points`, oldest first,
    with made-up but ordered dates and goals/assists split evenly enough
    to exercise the totals (goals = points, assists = 0, for simplicity --
    the exact goals/assists split doesn't matter for the streak length
    tests, only for the hand-summed real-example test below).
    """
    return [
        {"game_date": f"2026-12-{i + 1:02d}", "points": p, "goals": p, "assists": 0}
        for i, p in enumerate(points)
    ]


class TestComputePointStreaks:
    def test_empty_games_is_all_zero_not_an_error(self) -> None:
        result = compute_point_streaks([])
        assert result.status == "ok"
        assert result.current_point_streak.games == 0
        assert result.current_point_streak.start_date is None
        assert result.longest_point_streak.games == 0
        assert result.current_pointless_streak.games == 0

    def test_latest_game_no_point_gives_zero_current_streak(self) -> None:
        result = compute_point_streaks(_games([1, 2, 1, 0]))
        assert result.current_point_streak.games == 0
        assert result.current_point_streak.start_date is None
        assert result.current_pointless_streak.games == 1

    def test_trailing_run_of_points_is_the_current_streak(self) -> None:
        result = compute_point_streaks(_games([0, 1, 2, 1]))
        streak = result.current_point_streak
        assert streak.games == 3
        assert streak.start_date == "2026-12-02"
        assert streak.goals == 1 + 2 + 1
        assert streak.points == 1 + 2 + 1

    def test_longest_streak_need_not_be_the_current_one(self) -> None:
        # A 4-game hot run early, then a current pointless game.
        result = compute_point_streaks(_games([1, 1, 1, 1, 0]))
        assert result.longest_point_streak.games == 4
        assert result.longest_point_streak.start_date == "2026-12-01"
        assert result.longest_point_streak.end_date == "2026-12-04"
        assert result.current_point_streak.games == 0
        assert result.current_pointless_streak.games == 1

    def test_longest_streak_picks_the_longer_of_two_runs(self) -> None:
        result = compute_point_streaks(_games([1, 1, 0, 1, 1, 1, 0]))
        assert result.longest_point_streak.games == 3
        assert result.longest_point_streak.start_date == "2026-12-04"
        assert result.longest_point_streak.end_date == "2026-12-06"

    def test_all_games_pointless(self) -> None:
        result = compute_point_streaks(_games([0, 0, 0]))
        assert result.current_point_streak.games == 0
        assert result.longest_point_streak.games == 0
        assert result.current_pointless_streak.games == 3

    def test_hand_summed_real_example(self) -> None:
        # Hand-summed example (A4): a player goes scoreless, scoreless,
        # then 1G0A, 0G1A, 2G0A, 0G2A over his last four games -- a
        # current 4-game point streak with 3 goals, 3 assists, 6 points.
        games = [
            {"game_date": "2026-11-01", "points": 0, "goals": 0, "assists": 0},
            {"game_date": "2026-11-03", "points": 0, "goals": 0, "assists": 0},
            {"game_date": "2026-11-05", "points": 1, "goals": 1, "assists": 0},
            {"game_date": "2026-11-07", "points": 1, "goals": 0, "assists": 1},
            {"game_date": "2026-11-09", "points": 2, "goals": 2, "assists": 0},
            {"game_date": "2026-11-11", "points": 2, "goals": 0, "assists": 2},
        ]
        result = compute_point_streaks(games)
        streak = result.current_point_streak
        assert streak.games == 4
        assert streak.start_date == "2026-11-05"
        assert streak.goals == 1 + 0 + 2 + 0
        assert streak.assists == 0 + 1 + 0 + 2
        assert streak.points == 1 + 1 + 2 + 2
        assert result.longest_point_streak.games == 4
        assert result.current_pointless_streak.games == 0


class TestNotApplicableStreaks:
    def test_goalie_status_is_not_applicable_with_null_blocks(self) -> None:
        result = not_applicable_streaks()
        assert result.status == "not_applicable"
        assert result.current_point_streak is None
        assert result.longest_point_streak is None
        assert result.current_pointless_streak is None
        as_dict = result.to_dict()
        assert as_dict["current_point_streak"] is None
        assert as_dict["longest_point_streak"] is None
        assert as_dict["current_pointless_streak"] is None


class TestStreakOnFireQualifies:
    """The owner's brief's exact synthetic sequences for the PWHL
    parameter set (show 2, on_fire_min_streak_games=1,
    require_multipoint_game_in_streak=True): [2,1] on, [1,1,1] off,
    [2,1,0,1] off, [1,2,1] on.
    """

    def test_pwhl_two_then_one_qualifies(self) -> None:
        streak = compute_point_streaks(_games([2, 1])).current_point_streak
        assert streak_on_fire_qualifies(
            streak, on_fire_min_streak_games=1, require_multipoint_game_in_streak=True
        )

    def test_pwhl_three_singles_does_not_qualify(self) -> None:
        streak = compute_point_streaks(_games([1, 1, 1])).current_point_streak
        assert not streak_on_fire_qualifies(
            streak, on_fire_min_streak_games=1, require_multipoint_game_in_streak=True
        )

    def test_pwhl_multipoint_broken_by_zero_does_not_qualify(self) -> None:
        streak = compute_point_streaks(_games([2, 1, 0, 1])).current_point_streak
        assert not streak_on_fire_qualifies(
            streak, on_fire_min_streak_games=1, require_multipoint_game_in_streak=True
        )

    def test_pwhl_multipoint_in_middle_of_streak_qualifies(self) -> None:
        streak = compute_point_streaks(_games([1, 2, 1])).current_point_streak
        assert streak_on_fire_qualifies(
            streak, on_fire_min_streak_games=1, require_multipoint_game_in_streak=True
        )

    def test_nhl_style_no_multipoint_requirement_just_needs_length(self) -> None:
        streak = compute_point_streaks(_games([1, 1, 1, 1, 1])).current_point_streak
        assert streak_on_fire_qualifies(
            streak, on_fire_min_streak_games=5, require_multipoint_game_in_streak=False
        )

    def test_nhl_style_too_short_does_not_qualify(self) -> None:
        streak = compute_point_streaks(_games([1, 1, 1, 1])).current_point_streak
        assert not streak_on_fire_qualifies(
            streak, on_fire_min_streak_games=5, require_multipoint_game_in_streak=False
        )
