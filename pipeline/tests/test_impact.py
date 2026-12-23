"""Unit tests for metrics/impact.py (deployment-card new-insights task,
2026-12-23). Same synthetic-fixture style as test_line_effectiveness.py
-- real shift/shot JSON files written into a tmp_data_dir, zero network.
"""

from __future__ import annotations

import json
from pathlib import Path

from wingdex_pipeline.io_paths import shifts_file_path, shots_file_path
from wingdex_pipeline.metrics.impact import (
    STATUS_INSUFFICIENT_DATA,
    STATUS_NOT_APPLICABLE,
    STATUS_OK,
    compute_player_impact,
)

SMALL_IMPACT_CONFIG = {"min_on_ice_toi_minutes": 0.1, "established_on_ice_toi_minutes": 1.0}
SMALL_LINE_EFFECTIVENESS_CONFIG = {
    "min_shared_toi_minutes": 0.1,
    "established_shared_toi_minutes": 1.0,
    "settling_exposure_fraction": 0.5,
    "shrinkage_k_minutes": 0.1,
}


def _mmss(seconds: int) -> str:
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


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


def _shot(*, elapsed, shooter_team, outcome="shot"):
    return {
        "game_id": 1,
        "game_date": "2026-12-01",
        "period": 1,
        "time_in_period": _mmss(elapsed),
        "shooter_id": 1,
        "shooter_team": shooter_team,
        "goalie_id": 99,
        "blocker_id": None,
        "x": 0.0,
        "y": 0.0,
        "x_norm": 0.0,
        "y_norm": 0.0,
        "zone": "neutral_other",
        "shot_type": "wrist",
        "outcome": outcome,
        "strength_state": "ev",
    }


def _write_game(
    tmp_data_dir: Path,
    *,
    game_id: int,
    player_window: tuple[int, int],
    mate_window: tuple[int, int] | None,
    shots: list[dict],
    total_end: int = 1200,
):
    shift_dicts = [_shift(1, player_window[0], player_window[1])]
    if mate_window is not None:
        shift_dicts.append(_shift(2, mate_window[0], mate_window[1]))
    # 2 D whole game, tracked count always matched by an equal-sized
    # opponent presence -- so every moment reads as a clean EV segment
    # regardless of whether player 1/the mate are on the ice (strength
    # state only cares that tracked_count == opp_count, not that it's
    # literally 5 -- see deployment.py's _state_for_counts). Baseline 2
    # "always on" opponents mirror the 2 D; one extra opponent mirrors
    # player 1's own window, and (if given) another mirrors the mate's.
    for p in (10, 11):
        shift_dicts.append(_shift(p, 0, total_end))
    shift_dicts.append(_shift(201, 0, total_end, team="OPP", tracked=False))
    shift_dicts.append(_shift(202, 0, total_end, team="OPP", tracked=False))
    shift_dicts.append(_shift(203, player_window[0], player_window[1], team="OPP", tracked=False))
    if mate_window is not None:
        shift_dicts.append(_shift(204, mate_window[0], mate_window[1], team="OPP", tracked=False))

    shifts_path = shifts_file_path("nhl", "DET", game_id)
    shifts_path.parent.mkdir(parents=True, exist_ok=True)
    with shifts_path.open("w", encoding="utf-8") as f:
        json.dump({"shifts": shift_dicts}, f)

    shots_path = shots_file_path("nhl", "DET", game_id)
    shots_path.parent.mkdir(parents=True, exist_ok=True)
    with shots_path.open("w", encoding="utf-8") as f:
        json.dump({"shots": shots, "line_attribution_reliable": True}, f)


class TestComputePlayerImpact:
    def test_no_qualifying_games_is_insufficient_data(self, tmp_data_dir: Path) -> None:
        result = compute_player_impact(
            "nhl",
            "DET",
            1,
            game_ids=[999],
            top_mate_id=None,
            min_strength_segment_seconds=0,
            impact_config=SMALL_IMPACT_CONFIG,
            line_effectiveness_config=SMALL_LINE_EFFECTIVENESS_CONFIG,
        )
        assert result["on_ice"]["status"] == STATUS_INSUFFICIENT_DATA
        # No top_mate_id given -> not_applicable, not a forced comparison.
        assert result["with_without_top_linemate"]["status"] == STATUS_NOT_APPLICABLE

    def test_on_ice_vs_off_ice_split(self, tmp_data_dir: Path) -> None:
        # Player 1 on ice [0, 600); off ice [600, 1200). Shots split
        # cleanly by elapsed time so the on/off attribution is obvious.
        shots = [
            _shot(elapsed=100, shooter_team="DET"),  # on ice, for
            _shot(elapsed=200, shooter_team="DET"),  # on ice, for
            _shot(elapsed=300, shooter_team="OPP"),  # on ice, against
            _shot(elapsed=700, shooter_team="OPP"),  # off ice, against
            _shot(elapsed=800, shooter_team="OPP"),  # off ice, against
        ]
        _write_game(tmp_data_dir, game_id=1, player_window=(0, 600), mate_window=None, shots=shots)

        result = compute_player_impact(
            "nhl",
            "DET",
            1,
            game_ids=[1],
            top_mate_id=None,
            min_strength_segment_seconds=0,
            impact_config=SMALL_IMPACT_CONFIG,
            line_effectiveness_config=SMALL_LINE_EFFECTIVENESS_CONFIG,
        )
        on_ice = result["on_ice"]
        assert on_ice["status"] == STATUS_OK
        assert on_ice["on_ice"]["attempts_for"] == 2
        assert on_ice["on_ice"]["attempts_against"] == 1
        assert on_ice["off_ice"]["attempts_for"] == 0
        assert on_ice["off_ice"]["attempts_against"] == 2
        # On-ice share (2 of 3) clearly better than off-ice share (0 of 2).
        assert on_ice["on_ice"]["attempt_share"] > on_ice["off_ice"]["attempt_share"]
        # No mate given -> not_applicable, not a forced comparison.
        assert result["with_without_top_linemate"]["status"] == STATUS_NOT_APPLICABLE

    def test_with_without_top_linemate_split(self, tmp_data_dir: Path) -> None:
        # Player 1 on ice the whole game [0, 1200). Mate (player 2) on
        # ice only [0, 600) -- "together" for the first half, "alone"
        # for the second.
        shots = [
            _shot(elapsed=100, shooter_team="DET"),  # together, for
            _shot(elapsed=200, shooter_team="DET"),  # together, for
            _shot(elapsed=900, shooter_team="OPP"),  # alone, against
        ]
        _write_game(tmp_data_dir, game_id=1, player_window=(0, 1200), mate_window=(0, 600), shots=shots)

        result = compute_player_impact(
            "nhl",
            "DET",
            1,
            game_ids=[1],
            top_mate_id=2,
            min_strength_segment_seconds=0,
            impact_config=SMALL_IMPACT_CONFIG,
            line_effectiveness_config=SMALL_LINE_EFFECTIVENESS_CONFIG,
        )
        wo = result["with_without_top_linemate"]
        assert wo["status"] == STATUS_OK
        assert wo["mate_player_id"] == 2
        assert wo["with_mate"]["attempts_for"] == 2
        assert wo["with_mate"]["attempts_against"] == 0
        assert wo["without_mate"]["attempts_for"] == 0
        assert wo["without_mate"]["attempts_against"] == 1
        assert wo["with_mate"]["toi_seconds"] == 600
        assert wo["without_mate"]["toi_seconds"] == 600

    def test_a_mate_who_never_shares_ice_is_insufficient_not_a_crash(self, tmp_data_dir: Path) -> None:
        shots = [_shot(elapsed=100, shooter_team="DET")]
        # Mate window is None -> mate never dressed/had shifts this game.
        _write_game(tmp_data_dir, game_id=1, player_window=(0, 1200), mate_window=None, shots=shots)

        result = compute_player_impact(
            "nhl",
            "DET",
            1,
            game_ids=[1],
            top_mate_id=2,
            min_strength_segment_seconds=0,
            impact_config=SMALL_IMPACT_CONFIG,
            line_effectiveness_config=SMALL_LINE_EFFECTIVENESS_CONFIG,
        )
        assert result["on_ice"]["status"] == STATUS_OK
        assert result["with_without_top_linemate"]["status"] == STATUS_INSUFFICIENT_DATA

    def test_below_floor_toi_hides_the_number_instead_of_showing_a_badge(self, tmp_data_dir: Path) -> None:
        # Real on-ice data exists (10 minutes, same shape as the
        # on/off-ice split test above), but a much larger floor than
        # this player's own TOI means TIER_INSUFFICIENT -- which must
        # hide the shrunk number entirely (status insufficient_data),
        # the same way a below-floor percentile/style read is hidden
        # everywhere else in this codebase, never shown next to a
        # "too few games yet" badge as if it were a real early read.
        shots = [_shot(elapsed=100, shooter_team="DET")]
        _write_game(tmp_data_dir, game_id=1, player_window=(0, 600), mate_window=None, shots=shots)
        big_floor_config = {"min_on_ice_toi_minutes": 1000.0, "established_on_ice_toi_minutes": 2000.0}

        result = compute_player_impact(
            "nhl",
            "DET",
            1,
            game_ids=[1],
            top_mate_id=None,
            min_strength_segment_seconds=0,
            impact_config=big_floor_config,
            line_effectiveness_config=SMALL_LINE_EFFECTIVENESS_CONFIG,
        )
        on_ice = result["on_ice"]
        assert on_ice["status"] == STATUS_INSUFFICIENT_DATA
        assert on_ice["confidence_tier"] is None
        assert on_ice["on_ice"] is None
        assert on_ice["off_ice"] is None
        # games_used still reports honestly (real games seen), even
        # though no number is shown for them.
        assert on_ice["games_used"] == 1

    def test_with_without_below_floor_shared_toi_also_hides_the_number(self, tmp_data_dir: Path) -> None:
        shots = [_shot(elapsed=100, shooter_team="DET")]
        _write_game(tmp_data_dir, game_id=1, player_window=(0, 1200), mate_window=(0, 600), shots=shots)
        big_floor_le_config = {
            "min_shared_toi_minutes": 1000.0,
            "established_shared_toi_minutes": 2000.0,
            "settling_exposure_fraction": 0.5,
            "shrinkage_k_minutes": 0.1,
        }

        result = compute_player_impact(
            "nhl",
            "DET",
            1,
            game_ids=[1],
            top_mate_id=2,
            min_strength_segment_seconds=0,
            impact_config=SMALL_IMPACT_CONFIG,
            line_effectiveness_config=big_floor_le_config,
        )
        wo = result["with_without_top_linemate"]
        assert wo["status"] == STATUS_INSUFFICIENT_DATA
        assert wo["mate_player_id"] == 2
        assert wo["confidence_tier"] is None
        assert wo["with_mate"] is None
        assert wo["without_mate"] is None
