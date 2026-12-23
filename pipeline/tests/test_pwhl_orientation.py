"""Unit tests for PWHL shot orientation derivation (orientation-
derivation task, 2026-12-23, docs/DATA-SOURCES.md 2.14).

`derive_period_orientations` is a pure function over already-parsed
`(x, y, outcome)` tuples grouped by (period, team_id) -- these tests
use small, hand-built synthetic inputs (never real fixtures, since the
point is to exercise each branch of the algorithm directly and
deterministically), plus one end-to-end test replaying the real,
already-cached raw play-by-play for all 3 finished Clutch games this
season to lock in the real, validated result reported alongside this
task (see docs/DATA-SOURCES.md 2.14's table).
"""

from __future__ import annotations

import json
from pathlib import Path

from wingdex_pipeline.league_config import shot_zones_config
from wingdex_pipeline.metrics.shots import zone_for
from wingdex_pipeline.sources.pwhl import (
    STATUS_ORIENTED,
    STATUS_UNORIENTED,
    _normalize_pwhl_shot_coords,
    _units_to_feet,
    derive_period_orientations,
)

CENTER_X = 285.0
CENTER_Y = 145.0
CACHE_DIR = Path(__file__).resolve().parents[2] / ".cache"


class TestDerivePeriodOrientations:
    def test_both_teams_have_opposite_goal_anchors_is_oriented(self) -> None:
        shots = {
            1: {
                "10": [(100.0, 150.0, "goal"), (120.0, 140.0, "save")],
                "4": [(480.0, 150.0, "goal"), (460.0, 160.0, "save")],
            }
        }
        result = derive_period_orientations(shots, rink_center_x=CENTER_X, rink_center_y=CENTER_Y)
        assert result[1].status == STATUS_ORIENTED
        assert result[1].attacking_side_by_team == {"10": -1, "4": 1}

    def test_one_team_anchor_infers_the_other_via_mutual_constraint(self) -> None:
        shots = {
            1: {
                "10": [(500.0, 150.0, "goal"), (480.0, 140.0, "save")],
                "4": [(100.0, 150.0, "save"), (110.0, 160.0, "block")],
            }
        }
        result = derive_period_orientations(shots, rink_center_x=CENTER_X, rink_center_y=CENTER_Y)
        assert result[1].status == STATUS_ORIENTED
        assert result[1].attacking_side_by_team == {"10": 1, "4": -1}

    def test_no_goal_either_team_is_unoriented(self) -> None:
        shots = {
            1: {
                "10": [(100.0, 150.0, "save")] * 3,
                "4": [(480.0, 150.0, "save")] * 3,
            }
        }
        result = derive_period_orientations(shots, rink_center_x=CENTER_X, rink_center_y=CENTER_Y)
        assert result[1].status == STATUS_UNORIENTED
        assert result[1].reason == "no_goal_evidence_this_period"
        assert result[1].attacking_side_by_team == {}

    def test_both_teams_goal_evidence_same_side_is_unoriented(self) -> None:
        # The real, confirmed-live contradiction this task validated
        # against (game 373 period 3): both teams' own goals land on
        # the SAME side of center, a physical impossibility if both
        # are genuine anchors -- must be caught, not resolved.
        shots = {
            1: {
                "10": [(500.0, 150.0, "goal")],
                "4": [(520.0, 150.0, "goal")],
            }
        }
        result = derive_period_orientations(shots, rink_center_x=CENTER_X, rink_center_y=CENTER_Y)
        assert result[1].status == STATUS_UNORIENTED
        assert result[1].reason == "both_teams_goal_evidence_same_side"

    def test_conflicting_goals_within_one_team_is_unoriented(self) -> None:
        shots = {
            1: {
                "10": [(500.0, 150.0, "goal"), (100.0, 150.0, "goal")],
                "4": [(100.0, 150.0, "save")],
            }
        }
        result = derive_period_orientations(shots, rink_center_x=CENTER_X, rink_center_y=CENTER_Y)
        assert result[1].status == STATUS_UNORIENTED
        assert result[1].reason == "conflicting_goal_evidence_same_team"

    def test_median_contradicting_inferred_side_is_unoriented(self) -> None:
        # The real, confirmed-live case this task validated against
        # (game 386 period 3): a team's own goal says one side, but
        # its own shot median (enough shots to be meaningful) sits
        # clearly on the OTHER side -- never resolved by trusting
        # either signal, always unoriented.
        shots = {
            1: {
                "10": [(50.0, 150.0, "goal")] + [(480.0, 150.0, "save")] * 5,
                "4": [(480.0, 150.0, "save")] * 3,
            }
        }
        result = derive_period_orientations(shots, rink_center_x=CENTER_X, rink_center_y=CENTER_Y)
        assert result[1].status == STATUS_UNORIENTED
        assert result[1].reason == "shot_median_contradicts_orientation"

    def test_median_check_is_skipped_below_the_minimum_shot_count(self) -> None:
        # Same shape as the contradiction above, but team "10" only has
        # 2 shots total this period (1 goal + 1 save, below
        # min_shots_for_median=3 by default, which counts every shot
        # including the goal) -- too few to treat its median as real
        # evidence either way, so the period stays oriented off the
        # goal anchor alone.
        shots = {
            1: {
                "10": [(50.0, 150.0, "goal"), (480.0, 150.0, "save")],
                "4": [(480.0, 150.0, "save")] * 3,
            }
        }
        result = derive_period_orientations(shots, rink_center_x=CENTER_X, rink_center_y=CENTER_Y)
        assert result[1].status == STATUS_ORIENTED
        assert result[1].attacking_side_by_team == {"10": -1, "4": 1}

    def test_median_within_center_margin_is_inconclusive_not_contradicting(self) -> None:
        shots = {
            1: {
                "10": [(50.0, 150.0, "goal")] + [(290.0, 150.0, "save")] * 5,
                "4": [(480.0, 150.0, "save")] * 3,
            }
        }
        result = derive_period_orientations(shots, rink_center_x=CENTER_X, rink_center_y=CENTER_Y)
        assert result[1].status == STATUS_ORIENTED

    def test_not_exactly_two_teams_is_unoriented(self) -> None:
        shots = {1: {"10": [(100.0, 150.0, "goal")]}}
        result = derive_period_orientations(shots, rink_center_x=CENTER_X, rink_center_y=CENTER_Y)
        assert result[1].status == STATUS_UNORIENTED
        assert result[1].reason == "not_exactly_two_teams"

    def test_each_period_is_independent_no_fixed_alternation(self) -> None:
        # No periods-1-and-3-match/period-2-opposite assumption: period
        # 1 says team "10" attacks low, period 2 says it attacks HIGH
        # (a real, confirmed-live finding, docs/DATA-SOURCES.md 2.12.3)
        # -- both must be honored independently, not forced to agree.
        shots = {
            1: {"10": [(50.0, 150.0, "goal")], "4": [(500.0, 150.0, "goal")]},
            2: {"10": [(500.0, 150.0, "goal")], "4": [(50.0, 150.0, "goal")]},
        }
        result = derive_period_orientations(shots, rink_center_x=CENTER_X, rink_center_y=CENTER_Y)
        assert result[1].attacking_side_by_team == {"10": -1, "4": 1}
        assert result[2].attacking_side_by_team == {"10": 1, "4": -1}


class TestNormalizePwhlShotCoords:
    def test_high_attacking_side_is_a_no_op(self) -> None:
        x, y = _normalize_pwhl_shot_coords(
            500.0, 200.0, attacking_side=1, rink_center_x=285, rink_center_y=145
        )
        assert (x, y) == (500.0, 200.0)

    def test_low_attacking_side_mirrors_about_center(self) -> None:
        x, y = _normalize_pwhl_shot_coords(
            50.0, 100.0, attacking_side=-1, rink_center_x=285, rink_center_y=145
        )
        assert x == 2 * 285 - 50.0
        assert y == 2 * 145 - 100.0


class TestUnitsToFeet:
    """Real-rink-graphic task, 2026-12-23: converts a post-mirror PWHL
    raw-unit coordinate into real feet, same convention as NHL. The
    anchor points below are the real ones the x-axis scale factor was
    fit from (docs/DATA-SOURCES.md's dated entry has the full
    derivation) -- checked here as a regression guard on the config
    constants, not re-derived.
    """

    CENTER_X = 285.0
    CENTER_Y = 145.0
    UNITS_PER_FOOT_X = 2.854
    UNITS_PER_FOOT_Y = 3.5

    def _convert(self, x: float, y: float) -> tuple[float, float]:
        return _units_to_feet(
            x,
            y,
            rink_center_x=self.CENTER_X,
            rink_center_y=self.CENTER_Y,
            units_per_foot_x=self.UNITS_PER_FOOT_X,
            units_per_foot_y=self.UNITS_PER_FOOT_Y,
        )

    def test_center_ice_maps_to_the_origin(self) -> None:
        x, y = self._convert(285.0, 145.0)
        assert x == 0.0
        assert y == 0.0

    def test_the_boards_anchor_maps_to_100_feet(self) -> None:
        # The config constant is rounded to 3 decimals, so the fit's own
        # anchor points land within a couple tenths of a foot, not exact.
        x, _ = self._convert(570.0, 145.0)
        assert abs(x - 100.0) < 0.2

    def test_the_goal_line_anchor_maps_to_89_feet(self) -> None:
        x, _ = self._convert(539.0, 145.0)
        assert abs(x - 89.0) < 0.2

    def test_the_blue_line_anchor_maps_to_25_feet(self) -> None:
        x, _ = self._convert(356.0, 145.0)
        assert abs(x - 25.0) < 0.2

    def test_y_axis_uses_its_own_independent_scale(self) -> None:
        # The two axes are NOT the same units/foot (a real, documented
        # finding -- see this function's own docstring) -- converting
        # the same raw offset on each axis must give different feet.
        x, _ = self._convert(285.0 + 100.0, 145.0)
        _, y = self._convert(285.0, 145.0 + 100.0)
        assert x != y


class TestZoneForRealGoalNoLongerFallsThroughToTheCatchAll:
    """Regression test for the real, confirmed zone-map gap this task
    fixed: game 370's period-1 goal at raw (104, 217) used to normalize
    (old units-only convention) to (466, 73), which fell into the old
    'neutral_other' catch-all because of a real hole in the pre-retile
    zone map (between high_slot's y-range and the point zones' x-range
    at that same depth). With the full feet conversion plus the
    retiled, gapless zone map, this exact real point must land in a
    real named zone, not either catch-all.
    """

    def test_real_goal_lands_in_a_named_zone_not_a_catch_all(self) -> None:
        zones = shot_zones_config("pwhl")
        x_units_mirrored, y_units_mirrored = 466.0, 73.0
        x_feet, y_feet = _units_to_feet(
            x_units_mirrored,
            y_units_mirrored,
            rink_center_x=zones["rink_center_x"],
            rink_center_y=zones["rink_center_y"],
            units_per_foot_x=zones["units_per_foot_x"],
            units_per_foot_y=zones["units_per_foot_y"],
        )
        key = zone_for(x_feet, y_feet, zones)
        assert key not in {"other_offensive_zone", "long_range_other"}


class TestRealGameReplay:
    def _by_period_team(self, game_id: int) -> dict[int, dict[str, list[tuple[float, float, str]]]]:
        cache_path = CACHE_DIR / f"pwhl-game{game_id}-pxp.json"
        with cache_path.open() as f:
            raw = json.load(f)
        events = raw["GC"]["Pxpverbose"]
        by_period_team: dict[int, dict[str, list[tuple[float, float, str]]]] = {}
        for ev in events:
            if ev.get("event") not in ("shot", "blocked_shot"):
                continue
            period = int(ev["period_id"])
            team = str(ev["team_id"])
            x, y = float(ev["x_location"]), float(ev["y_location"])
            quality = str(ev.get("quality")) if ev.get("quality") is not None else None
            is_block = ev["event"] == "blocked_shot"
            outcome = "goal" if quality in ("5", "6") else ("block" if is_block else "save")
            by_period_team.setdefault(period, {}).setdefault(team, []).append((x, y, outcome))
        return by_period_team

    def test_real_games_reproduce_the_validated_coverage(self) -> None:
        if not CACHE_DIR.exists():
            import pytest

            pytest.skip(".cache/ raw PWHL probe responses not present in this checkout")

        zones = shot_zones_config("pwhl")
        expected_oriented_shots = {370: 89, 373: 17, 386: 27}
        expected_total_shots = {370: 89, 373: 65, 386: 76}
        for game_id in (370, 373, 386):
            cache_path = CACHE_DIR / f"pwhl-game{game_id}-pxp.json"
            if not cache_path.exists():
                import pytest

                pytest.skip(f"{cache_path} not present in this checkout")
            by_period_team = self._by_period_team(game_id)
            results = derive_period_orientations(
                by_period_team, rink_center_x=zones["rink_center_x"], rink_center_y=zones["rink_center_y"]
            )
            total = 0
            oriented = 0
            for period, teams in by_period_team.items():
                n = sum(len(rows) for rows in teams.values())
                total += n
                if results[period].status == STATUS_ORIENTED:
                    oriented += n
            assert total == expected_total_shots[game_id]
            assert oriented == expected_oriented_shots[game_id]
