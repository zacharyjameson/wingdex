"""Unit tests for metrics/line_effectiveness.py. Pure-function tests use
synthetic dicts directly; the orchestration tests write minimal real
files via io_paths helpers into a tmp_data_dir (see conftest.py) --
zero network either way, this module only ever aggregates
already-ingested shift/shot documents.
"""

from __future__ import annotations

import json
from pathlib import Path

from wingdex_pipeline.io_paths import game_file_path, shifts_file_path, shots_file_path
from wingdex_pipeline.metrics.line_effectiveness import (
    STATUS_INSUFFICIENT_SHARED_ICE_TIME,
    STATUS_OK,
    STYLE_BALANCED,
    STYLE_DRIVES_OFFENSE,
    STYLE_GETTING_OUTSHOT,
    STYLE_SUPPRESSES_CHANCES,
    STYLE_TWO_WAY,
    TeamBaseline,
    TrioAggregate,
    build_trio_entry,
    candidate_forward_trios,
    classify_style,
    compute_line_effectiveness,
)

SMALL_CONFIG = {
    "min_shared_toi_minutes": 1,
    "established_shared_toi_minutes": 3,
    "settling_exposure_fraction": 0.5,
    # A tiny prior strength (6 seconds) so shrinkage barely pulls the
    # synthetic numbers below away from their raw values -- the tests
    # assert RANKING ORDER, not exact shrunk numbers, and a tiny k
    # keeps that order easy to reason about by hand.
    "shrinkage_k_minutes": 0.1,
    "style_threshold_attempts_per_60": 4.0,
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


def _shot(*, elapsed, shooter_team, outcome, zone="neutral_other", period=1):
    return {
        "game_id": 1,
        "game_date": "2026-12-01",
        "period": period,
        "time_in_period": _mmss(elapsed),
        "shooter_id": 1,
        "shooter_team": shooter_team,
        "goalie_id": 99,
        "blocker_id": None,
        "x": 0.0,
        "y": 0.0,
        "x_norm": 0.0,
        "y_norm": 0.0,
        "zone": zone,
        "shot_type": "wrist",
        "outcome": outcome,
        "strength_state": "ev",
    }


def _write_fixture(
    tmp_data_dir: Path,
    *,
    forward_ids: tuple[int, ...],
    shift_windows: list[tuple[tuple[int, ...], int, int]],
    shots: list[dict],
    line_attribution_reliable: bool = True,
) -> None:
    """One game (id=1, 2026-12-01) with two tracked defensemen (10, 11)
    on the ice the whole time and 5 opponents on the ice the whole
    time, so every tracked forward sub-window reads as a clean 5v5 `ev`
    segment (3 forwards + 2 D vs 5 opponents) -- the same pattern
    test_lines.py's `_one_game_two_lines_no_overlap` already uses.
    `shift_windows` is a list of (player_ids, start, end) to write one
    shift per player per window.
    """
    game_path = game_file_path("nhl", "DET", 1)
    game_path.parent.mkdir(parents=True, exist_ok=True)
    skaters = [
        {"player_id": p, "name": f"Player {p}", "position": "C", "position_group": "forward"}
        for p in forward_ids
    ] + [
        {"player_id": p, "name": f"D {p}", "position": "D", "position_group": "defense"}
        for p in (10, 11)
    ]
    with game_path.open("w", encoding="utf-8") as f:
        json.dump({"game_id": 1, "game_date": "2026-12-01", "skaters": skaters}, f)

    total_end = max(end for _, _, end in shift_windows)
    shift_dicts = []
    for player_ids, start, end in shift_windows:
        for p in player_ids:
            shift_dicts.append(_shift(p, start, end))
    for p in (10, 11):
        shift_dicts.append(_shift(p, 0, total_end))
    for p in (101, 102, 103, 104, 105):
        shift_dicts.append(_shift(p, 0, total_end, team="OPP", tracked=False))

    shifts_path = shifts_file_path("nhl", "DET", 1)
    shifts_path.parent.mkdir(parents=True, exist_ok=True)
    with shifts_path.open("w", encoding="utf-8") as f:
        json.dump({"shifts": shift_dicts}, f)

    shots_path = shots_file_path("nhl", "DET", 1)
    shots_path.parent.mkdir(parents=True, exist_ok=True)
    with shots_path.open("w", encoding="utf-8") as f:
        json.dump({"shots": shots, "line_attribution_reliable": line_attribution_reliable}, f)


class TestClassifyStyle:
    def test_drives_offense_only(self):
        style = classify_style(
            shrunk_for_per_60=20.0,
            shrunk_against_per_60=10.0,
            baseline_for_per_60=10.0,
            baseline_against_per_60=10.0,
            threshold=4.0,
        )
        assert style == STYLE_DRIVES_OFFENSE

    def test_suppresses_chances_only(self):
        style = classify_style(
            shrunk_for_per_60=10.0,
            shrunk_against_per_60=2.0,
            baseline_for_per_60=10.0,
            baseline_against_per_60=10.0,
            threshold=4.0,
        )
        assert style == STYLE_SUPPRESSES_CHANCES

    def test_two_way_when_both_clear(self):
        style = classify_style(
            shrunk_for_per_60=20.0,
            shrunk_against_per_60=2.0,
            baseline_for_per_60=10.0,
            baseline_against_per_60=10.0,
            threshold=4.0,
        )
        assert style == STYLE_TWO_WAY

    def test_getting_outshot_when_both_bad(self):
        style = classify_style(
            shrunk_for_per_60=2.0,
            shrunk_against_per_60=20.0,
            baseline_for_per_60=10.0,
            baseline_against_per_60=10.0,
            threshold=4.0,
        )
        assert style == STYLE_GETTING_OUTSHOT

    def test_balanced_when_within_threshold(self):
        style = classify_style(
            shrunk_for_per_60=11.0,
            shrunk_against_per_60=9.0,
            baseline_for_per_60=10.0,
            baseline_against_per_60=10.0,
            threshold=4.0,
        )
        assert style == STYLE_BALANCED


class TestCandidateForwardTrios:
    def test_only_trios_with_all_three_pairwise_edges_are_returned(self):
        # Forwards 1,2,3 share the ice with each other; forward 4 never
        # shares the ice with anyone -- should never form a trio.
        shifts = (
            [_shift(p, 0, 600) for p in (1, 2, 3)]
            + [_shift(4, 600, 1200)]
            + [_shift(p, 0, 1200, team="OPP", tracked=False) for p in (101, 102, 103)]
        )
        position_group = {p: "forward" for p in (1, 2, 3, 4)}
        trios = candidate_forward_trios([shifts], position_group, min_strength_segment_seconds=0)
        assert (1, 2, 3) in trios
        assert not any(4 in t for t in trios)

    def test_defense_players_are_excluded_even_with_overlap(self):
        shifts = [_shift(p, 0, 600) for p in (1, 2, 3)] + [
            _shift(p, 0, 600, team="OPP", tracked=False) for p in (101, 102, 103)
        ]
        position_group = {1: "forward", 2: "forward", 3: "defense"}
        trios = candidate_forward_trios([shifts], position_group, min_strength_segment_seconds=0)
        assert trios == []


class TestComputeLineEffectivenessRanking:
    """The required synthetic test: ranking must follow attempt SHARE,
    never goals -- in both directions.
    """

    def test_scoreless_suppressing_trio_outranks_scoring_but_outshot_trio(
        self, tmp_data_dir: Path
    ) -> None:
        # Trio A (1,2,3), on ice 0-300s: 0 goals either way, but a
        # clearly good attempt share (6 for, 2 against -- 0.75).
        # Trio B (4,5,6), on ice 300-600s: scores 2 goals (both its
        # only "for" attempts) but is heavily outshot (2 for, 10
        # against -- share ~0.167) -- productive on the scoreboard,
        # bad on the shot clock.
        shots = (
            [_shot(elapsed=e, shooter_team="DET", outcome="save") for e in (10, 30, 50, 70, 90, 110)]
            + [_shot(elapsed=e, shooter_team="OPP", outcome="save") for e in (150, 200)]
            + [_shot(elapsed=e, shooter_team="DET", outcome="goal") for e in (310, 320)]
            + [_shot(elapsed=e, shooter_team="OPP", outcome="save") for e in range(330, 530, 20)]
        )
        _write_fixture(
            tmp_data_dir,
            forward_ids=(1, 2, 3, 4, 5, 6),
            shift_windows=[((1, 2, 3), 0, 300), ((4, 5, 6), 300, 600)],
            shots=shots,
        )
        result = compute_line_effectiveness(
            "nhl", "DET", min_strength_segment_seconds=0, config_override=SMALL_CONFIG
        )
        assert result["status"] == STATUS_OK
        most_ids = {p["player_id"] for p in result["most_effective"]["players"]}
        least_ids = {p["player_id"] for p in result["least_effective"]["players"]}
        assert most_ids == {1, 2, 3}
        assert least_ids == {4, 5, 6}
        assert result["most_effective"]["goals_for"] == 0
        assert result["least_effective"]["goals_for"] == 2
        most_share = result["most_effective"]["shrunk_attempt_share"]
        least_share = result["least_effective"]["shrunk_attempt_share"]
        assert most_share > least_share

    def test_reverse_scoring_trio_with_better_share_still_outranks_scoreless_trio(
        self, tmp_data_dir: Path
    ) -> None:
        # Trio C (1,2,3), on ice 0-300s: scores 2 goals AND has the
        # clearly better attempt share (8 for incl. the 2 goals, 2
        # against -- 0.8). Trio D (4,5,6), on ice 300-600s: scoreless
        # AND has the worse share (2 for, 8 against -- 0.2). Ranking
        # must still follow share here too -- confirms the metric
        # isn't secretly anti-scoring, just share-driven either way.
        shots = (
            [_shot(elapsed=e, shooter_team="DET", outcome="goal") for e in (10, 30)]
            + [_shot(elapsed=e, shooter_team="DET", outcome="save") for e in (50, 70, 90, 110, 130, 150)]
            + [_shot(elapsed=e, shooter_team="OPP", outcome="save") for e in (170, 200)]
            + [_shot(elapsed=e, shooter_team="DET", outcome="save") for e in (310, 330)]
            + [_shot(elapsed=e, shooter_team="OPP", outcome="save") for e in range(350, 510, 20)]
        )
        _write_fixture(
            tmp_data_dir,
            forward_ids=(1, 2, 3, 4, 5, 6),
            shift_windows=[((1, 2, 3), 0, 300), ((4, 5, 6), 300, 600)],
            shots=shots,
        )
        result = compute_line_effectiveness(
            "nhl", "DET", min_strength_segment_seconds=0, config_override=SMALL_CONFIG
        )
        assert result["status"] == STATUS_OK
        most_ids = {p["player_id"] for p in result["most_effective"]["players"]}
        least_ids = {p["player_id"] for p in result["least_effective"]["players"]}
        assert most_ids == {1, 2, 3}
        assert least_ids == {4, 5, 6}
        assert result["most_effective"]["goals_for"] == 2
        assert result["least_effective"]["goals_for"] == 0
        most_share = result["most_effective"]["shrunk_attempt_share"]
        least_share = result["least_effective"]["shrunk_attempt_share"]
        assert most_share > least_share

    def test_trios_below_the_shared_minutes_floor_are_never_ranked(self, tmp_data_dir: Path) -> None:
        # Both trios share well under the 1-minute floor (10 seconds
        # each) -- neither should be enumerated at all.
        shots = [_shot(elapsed=5, shooter_team="DET", outcome="save")]
        _write_fixture(
            tmp_data_dir,
            forward_ids=(1, 2, 3, 4, 5, 6),
            shift_windows=[((1, 2, 3), 0, 10), ((4, 5, 6), 10, 20)],
            shots=shots,
        )
        result = compute_line_effectiveness(
            "nhl", "DET", min_strength_segment_seconds=0, config_override=SMALL_CONFIG
        )
        assert result["status"] == STATUS_INSUFFICIENT_SHARED_ICE_TIME
        assert result["most_effective"] is None
        assert result["least_effective"] is None

    def test_coverage_fields_reflect_the_one_qualifying_game(self, tmp_data_dir: Path) -> None:
        shots = [_shot(elapsed=e, shooter_team="DET", outcome="save") for e in (10, 30, 50)] + [
            _shot(elapsed=e, shooter_team="OPP", outcome="save") for e in (310, 330, 350)
        ]
        _write_fixture(
            tmp_data_dir,
            forward_ids=(1, 2, 3, 4, 5, 6),
            shift_windows=[((1, 2, 3), 0, 300), ((4, 5, 6), 300, 600)],
            shots=shots,
        )
        result = compute_line_effectiveness(
            "nhl", "DET", min_strength_segment_seconds=0, config_override=SMALL_CONFIG
        )
        assert result["games_with_shift_and_shot_data"] == 1
        assert result["games_played"] == 1
        assert result["since_date"] == "2026-12-01"
        assert result["through_date"] == "2026-12-01"

    def test_unreliable_line_attribution_game_is_excluded_from_qualifying_set(
        self, tmp_data_dir: Path
    ) -> None:
        # PWHL Phase 1 (2026-12-23): a game whose shots file has
        # line_attribution_reliable=False (scorer-on-ice alignment
        # below ingest.py's threshold) has real shots and shifts on
        # disk but must never be used for trio attribution -- the only
        # game on file here is unreliable, so the qualifying set is
        # empty, same honest "insufficient" result as having no shot
        # data at all.
        shots = [_shot(elapsed=e, shooter_team="DET", outcome="save") for e in (10, 30, 50)] + [
            _shot(elapsed=e, shooter_team="OPP", outcome="save") for e in (310, 330, 350)
        ]
        _write_fixture(
            tmp_data_dir,
            forward_ids=(1, 2, 3, 4, 5, 6),
            shift_windows=[((1, 2, 3), 0, 300), ((4, 5, 6), 300, 600)],
            shots=shots,
            line_attribution_reliable=False,
        )
        result = compute_line_effectiveness(
            "nhl", "DET", min_strength_segment_seconds=0, config_override=SMALL_CONFIG
        )
        assert result["status"] == STATUS_INSUFFICIENT_SHARED_ICE_TIME
        assert result["games_with_shift_and_shot_data"] == 0

    def test_both_leagues_now_supported(self) -> None:
        # PWHL flipped true 2026-12-23 (Phase 1+2, real shot events now
        # ingested) -- was the known-false example here before that.
        from wingdex_pipeline.league_config import line_effectiveness_supported

        assert line_effectiveness_supported("nhl") is True
        assert line_effectiveness_supported("pwhl") is True

    def test_not_available_for_league_short_circuits_without_reading_disk(self) -> None:
        # Simulate an unsupported league via a monkeypatched capability
        # check (no real league has this false now) -- the team_summary
        # short-circuit must never touch shifts_dir/shots_dir/game docs
        # for a team that doesn't even exist on disk.
        from unittest.mock import patch

        from wingdex_pipeline.metrics.team_summary import _line_effectiveness_field

        with patch(
            "wingdex_pipeline.metrics.team_summary.line_effectiveness_supported",
            return_value=False,
        ):
            result = _line_effectiveness_field("nhl", "DOES_NOT_EXIST_ON_DISK")
        assert result["status"] == "not_available_for_league"


class TestBuildTrioEntryZoneOmission:
    """PWHL Phase 1 (2026-12-23): a league with real shot events but no
    zone/orientation data (shot_location capability false) must get
    null slot_for/slot_against/slot_for_per_60/slot_against_per_60 --
    never a false zero, since `aggregate_trio_across_games` simply
    never increments these for a shot whose zone is None.
    """

    def _agg(self) -> TrioAggregate:
        return TrioAggregate(
            shared_ev_seconds=600,
            games_together=2,
            attempts_for=10,
            attempts_against=8,
            on_goal_for=6,
            on_goal_against=5,
            missed_for=0,
            missed_against=0,
            blocked_for=4,
            blocked_against=3,
            slot_for=0,
            slot_against=0,
            goals_for=1,
            goals_against=0,
        )

    def _baseline(self) -> TeamBaseline:
        return TeamBaseline(
            ev_seconds=3600,
            attempts_for=100,
            attempts_against=100,
            attempts_for_per_60=10.0,
            attempts_against_per_60=10.0,
            attempt_share=0.5,
        )

    def test_zone_fields_are_null_when_unavailable(self) -> None:
        entry = build_trio_entry(
            (1, 2, 3),
            self._agg(),
            baseline=self._baseline(),
            display_by_player={},
            config=SMALL_CONFIG,
            zone_data_available=False,
        )
        assert entry["slot_for"] is None
        assert entry["slot_against"] is None
        assert entry["slot_for_per_60"] is None
        assert entry["slot_against_per_60"] is None

    def test_zone_fields_are_real_numbers_when_available(self) -> None:
        entry = build_trio_entry(
            (1, 2, 3),
            self._agg(),
            baseline=self._baseline(),
            display_by_player={},
            config=SMALL_CONFIG,
            zone_data_available=True,
        )
        assert entry["slot_for"] == 0
        assert entry["slot_against"] == 0
        assert entry["slot_for_per_60"] == 0.0
        assert entry["slot_against_per_60"] == 0.0

    def test_default_is_zone_available_true(self) -> None:
        # NHL callers don't pass zone_data_available explicitly --
        # confirm the default keeps NHL's existing behavior unchanged.
        entry = build_trio_entry(
            (1, 2, 3),
            self._agg(),
            baseline=self._baseline(),
            display_by_player={},
            config=SMALL_CONFIG,
        )
        assert entry["slot_for"] == 0
        assert entry["slot_for_per_60"] == 0.0
