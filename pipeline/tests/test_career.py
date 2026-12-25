from __future__ import annotations

import json
from pathlib import Path

import pytest

from wingdex_pipeline.io_paths import career_doc_path
from wingdex_pipeline.metrics.career import (
    CAREER_FETCH_CIRCUIT_BREAKER_THRESHOLD,
    CAREER_MIN_PRIOR_GAMES,
    CAREER_MIN_PRIOR_SHOTS_AGAINST,
    CAREER_MIN_PRIOR_TOI_SECONDS,
    CAREER_SEASON_LO,
    NO_PRIOR_SEASONS_LABEL,
    NOT_ENOUGH_CAREER_DATA_LABEL,
    build_goalie_career_document,
    build_skater_career_document,
    career_direction_labels,
    career_too_few_events_label,
    classify_career_direction,
    ensure_career_baselines,
    load_existing_career_baselines,
    previous_season_id,
)
from wingdex_pipeline.metrics.rates import GOALIE_RATE_SPECS, SKATER_RATE_SPECS
from wingdex_pipeline.metrics.trend import NoiseEstimate
from wingdex_pipeline.schema_validate import SchemaValidationError
from wingdex_pipeline.schema_version import CURRENT_SCHEMA_VERSION
from wingdex_pipeline.sources.nhl import FetchedStatsRows

CURRENT_SEASON = "20262027"
PRIOR_SEASON_HI = previous_season_id(CURRENT_SEASON)  # "20252026"


# These helpers build rows in the NEW name-filtered, isAggregate=true
# shape (one row per matching player, summing every season/team
# server-side -- see docs/DATA-SOURCES.md 1.9.3), NOT the old
# one-row-per-prior-season shape. `build_*_career_document` now expects
# its FetchedStatsRows.rows to already be filtered down to the target
# player_id (see metrics/career.py's `_matching_rows` /
# `ensure_career_baselines`), so every row here carries a `playerId`.
def _agg_summary_row(
    player_id: int, *, games_played: int, toi_per_game: float, points: int, shots: int
) -> dict:
    return {
        "playerId": player_id,
        "gamesPlayed": games_played,
        "timeOnIcePerGame": toi_per_game,
        "points": points,
        "shots": shots,
    }


def _agg_realtime_row(player_id: int, *, hits: int, blocked_shots: int) -> dict:
    return {"playerId": player_id, "hits": hits, "blockedShots": blocked_shots}


def _agg_goalie_row(
    player_id: int, *, games_played: int, toi_seconds: int, shots_against: int, saves: int, goals_against: int
) -> dict:
    return {
        "playerId": player_id,
        "gamesPlayed": games_played,
        "timeOnIce": toi_seconds,
        "shotsAgainst": shots_against,
        "saves": saves,
        "goalsAgainst": goals_against,
    }


def _fetched(
    rows: list[dict], *, endpoint: str = "https://api.nhle.com/stats/rest/en/skater/summary"
) -> FetchedStatsRows:
    return FetchedStatsRows(
        rows=rows, raw_bytes=json.dumps(rows).encode("utf-8"), source_endpoint=endpoint, rows_truncated=False
    )


class TestBuildSkaterCareerDocument:
    def test_qualifying_career_gets_ok_status_and_ratio_of_sums_baseline(self) -> None:
        # One aggregate row (isAggregate=true already summed every prior
        # season/team server-side -- see docs/DATA-SOURCES.md 1.9.3),
        # well above both thresholds: 90 GP, 90*1200s = 108000s TOI. 50
        # prior points over 108000s TOI -> points/60 = 50/(108000/3600)
        # = 50/30 = 1.6667.
        summary = _fetched([_agg_summary_row(1, games_played=90, toi_per_game=1200.0, points=50, shots=120)])
        realtime = _fetched(
            [_agg_realtime_row(1, hits=20, blocked_shots=10)],
            endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
        )
        doc = build_skater_career_document(
            summary,
            realtime,
            league="nhl",
            player_id=1,
            current_season=CURRENT_SEASON,
            fetched_at="2026-12-16T00:00:00+00:00",
        )
        assert doc["status"] == "ok"
        assert doc["prior_games"] == 90
        assert doc["prior_toi_seconds"] == 108000
        # [season_lo, season_hi] query bound (schema_version 7 meaning
        # change, see career_baseline.schema.json), NOT an enumerated
        # per-season list -- the aggregate fetch can't see individual
        # seasons anymore.
        assert doc["prior_seasons_included"] == [int(CAREER_SEASON_LO), int(PRIOR_SEASON_HI)]
        points_baseline = doc["baselines"]["points_per_60"]
        assert points_baseline["value"] == round(50 / 30, 3)
        assert points_baseline["numerator_sum"] == 50
        assert points_baseline["denominator_sum"] == 108000
        assert len(doc["sources"]) == 2
        assert all(len(s["raw_response_hash"]) == 64 for s in doc["sources"])

        # Per-game baselines: GAMES (90) as the denominator instead of
        # TOI seconds -- 50 prior points / 90 prior games.
        points_per_game_baseline = doc["baselines"]["points_per_game"]
        assert points_per_game_baseline["numerator_sum"] == 50
        assert points_per_game_baseline["denominator_sum"] == 90
        assert points_per_game_baseline["value"] == round(50 / 90, 3)
        shots_per_game_baseline = doc["baselines"]["shots_per_game"]
        assert shots_per_game_baseline["denominator_sum"] == 90
        assert shots_per_game_baseline["numerator_sum"] == 120

    def test_short_career_below_both_thresholds_is_not_enough_career_data(self) -> None:
        # 40 GP and ~30000s TOI -- below both CAREER_MIN_PRIOR_GAMES (82)
        # and CAREER_MIN_PRIOR_TOI_SECONDS (60000), the explicit "short
        # career" case the owner asked for.
        summary = _fetched([_agg_summary_row(2, games_played=40, toi_per_game=750.0, points=10, shots=30)])
        realtime = _fetched(
            [_agg_realtime_row(2, hits=5, blocked_shots=2)],
            endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
        )
        doc = build_skater_career_document(
            summary, realtime, league="nhl", player_id=2, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["status"] == "not_enough_career_data"
        assert doc["prior_games"] == 40

    def test_enough_games_but_not_enough_toi_is_still_not_enough_career_data(self) -> None:
        # Both conditions are required (AND), not either -- 82+ GP but
        # under the TOI floor (a lot of very-low-minute games) must
        # still fail the gate.
        summary = _fetched([_agg_summary_row(3, games_played=90, toi_per_game=600.0, points=10, shots=30)])
        realtime = _fetched(
            [_agg_realtime_row(3, hits=5, blocked_shots=2)],
            endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
        )
        doc = build_skater_career_document(
            summary, realtime, league="nhl", player_id=3, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["prior_games"] == 90
        assert doc["prior_toi_seconds"] == 54000
        assert doc["status"] == "not_enough_career_data"

    def test_zero_prior_rows_is_no_prior_seasons(self) -> None:
        # The caller (ensure_career_baselines' _matching_rows) already
        # filters to our playerId before calling this -- a true rookie
        # means that filtered list is empty, same as a genuinely empty
        # API response (`total: 0`, confirmed live for a true rookie --
        # see docs/DATA-SOURCES.md 1.9.3 round 3).
        summary = _fetched([])
        realtime = _fetched([], endpoint="https://api.nhle.com/stats/rest/en/skater/realtime")
        doc = build_skater_career_document(
            summary, realtime, league="nhl", player_id=4, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["status"] == "no_prior_seasons"
        assert doc["prior_seasons_included"] == []
        assert doc["prior_games"] == 0
        assert doc["baselines"]["points_per_60"]["value"] is None

    def test_exactly_at_both_thresholds_is_ok(self) -> None:
        # Boundary is inclusive -- same convention as the min-sample
        # threshold elsewhere in this project (>=, not >).
        toi_per_game = CAREER_MIN_PRIOR_TOI_SECONDS / CAREER_MIN_PRIOR_GAMES
        summary = _fetched(
            [
                _agg_summary_row(
                    5, games_played=CAREER_MIN_PRIOR_GAMES, toi_per_game=toi_per_game, points=50, shots=100
                )
            ]
        )
        realtime = _fetched(
            [_agg_realtime_row(5, hits=20, blocked_shots=10)],
            endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
        )
        doc = build_skater_career_document(
            summary, realtime, league="nhl", player_id=5, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["prior_games"] == CAREER_MIN_PRIOR_GAMES
        assert doc["prior_toi_seconds"] == CAREER_MIN_PRIOR_TOI_SECONDS
        assert doc["status"] == "ok"

    def test_one_below_toi_threshold_is_not_enough(self) -> None:
        toi_per_game = (CAREER_MIN_PRIOR_TOI_SECONDS - 1) / CAREER_MIN_PRIOR_GAMES
        summary = _fetched(
            [
                _agg_summary_row(
                    6, games_played=CAREER_MIN_PRIOR_GAMES, toi_per_game=toi_per_game, points=50, shots=100
                )
            ]
        )
        realtime = _fetched(
            [_agg_realtime_row(6, hits=20, blocked_shots=10)],
            endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
        )
        doc = build_skater_career_document(
            summary, realtime, league="nhl", player_id=6, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["prior_toi_seconds"] == CAREER_MIN_PRIOR_TOI_SECONDS - 1
        assert doc["status"] == "not_enough_career_data"

    def test_multiple_matched_rows_for_same_player_sum_without_double_counting(self) -> None:
        # Owner-required case (2026-12-18 review): defensive only, never
        # observed live -- isAggregate=true with a season range has
        # always returned exactly one row per matching player in every
        # live probe (see docs/DATA-SOURCES.md 1.9.3). But
        # _matching_rows filters on playerId alone, so if the API ever
        # DID return more than one row for the same player, this proves
        # they're summed correctly (41+41=82 GP, not silently dropped or
        # double-counted via some other bug) rather than assumed
        # impossible.
        summary = _fetched(
            [
                _agg_summary_row(7, games_played=41, toi_per_game=800.0, points=20, shots=60),
                _agg_summary_row(7, games_played=41, toi_per_game=800.0, points=20, shots=60),
            ]
        )
        realtime = _fetched(
            [
                _agg_realtime_row(7, hits=15, blocked_shots=5),
                _agg_realtime_row(7, hits=15, blocked_shots=5),
            ],
            endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
        )
        doc = build_skater_career_document(
            summary, realtime, league="nhl", player_id=7, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["status"] == "ok"
        assert doc["prior_games"] == 82
        assert doc["prior_toi_seconds"] == 41 * 800 * 2
        assert doc["baselines"]["points_per_60"]["numerator_sum"] == 40
        assert doc["baselines"]["hits_per_60"]["numerator_sum"] == 30

    def test_matched_in_summary_but_not_realtime_raises(self) -> None:
        # The caller already filtered both responses to our playerId --
        # if summary has a match but realtime doesn't, that's the two
        # reports disagreeing about this player, the same shape-mismatch
        # guard the old per-season design had (now keyed on "matched at
        # all," not on a shared seasonId).
        summary = _fetched([_agg_summary_row(8, games_played=82, toi_per_game=800.0, points=40, shots=120)])
        realtime = _fetched([], endpoint="https://api.nhle.com/stats/rest/en/skater/realtime")
        with pytest.raises(ValueError, match="skater/realtime"):
            build_skater_career_document(
                summary, realtime, league="nhl", player_id=8, current_season=CURRENT_SEASON, fetched_at="now"
            )


class TestBuildGoalieCareerDocument:
    def test_qualifying_career_gets_ok_status(self) -> None:
        summary = _fetched(
            [
                _agg_goalie_row(
                    10, games_played=40, toi_seconds=80000, shots_against=1200, saves=1100, goals_against=100
                )
            ],
            endpoint="https://api.nhle.com/stats/rest/en/goalie/summary",
        )
        doc = build_goalie_career_document(
            summary, league="nhl", player_id=10, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["status"] == "ok"
        assert doc["prior_shots_against"] == 1200
        assert doc["baselines"]["save_pct"]["value"] == round(1100 / 1200, 3)
        assert doc["prior_seasons_included"] == [int(CAREER_SEASON_LO), int(PRIOR_SEASON_HI)]

    def test_exactly_at_shots_against_threshold_is_ok(self) -> None:
        summary = _fetched(
            [
                _agg_goalie_row(
                    11,
                    games_played=30,
                    toi_seconds=60000,
                    shots_against=CAREER_MIN_PRIOR_SHOTS_AGAINST,
                    saves=900,
                    goals_against=80,
                )
            ],
            endpoint="https://api.nhle.com/stats/rest/en/goalie/summary",
        )
        doc = build_goalie_career_document(
            summary, league="nhl", player_id=11, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["status"] == "ok"

    def test_one_below_shots_against_threshold_is_not_enough(self) -> None:
        summary = _fetched(
            [
                _agg_goalie_row(
                    12,
                    games_played=30,
                    toi_seconds=60000,
                    shots_against=CAREER_MIN_PRIOR_SHOTS_AGAINST - 1,
                    saves=900,
                    goals_against=80,
                )
            ],
            endpoint="https://api.nhle.com/stats/rest/en/goalie/summary",
        )
        doc = build_goalie_career_document(
            summary, league="nhl", player_id=12, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["status"] == "not_enough_career_data"

    def test_zero_prior_rows_is_no_prior_seasons(self) -> None:
        summary = _fetched([], endpoint="https://api.nhle.com/stats/rest/en/goalie/summary")
        doc = build_goalie_career_document(
            summary, league="nhl", player_id=13, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["status"] == "no_prior_seasons"
        assert doc["prior_shots_against"] == 0
        assert doc["prior_seasons_included"] == []


class TestClassifyCareerDirection:
    # A big, powered career baseline that's always "ok" -- used by most
    # tests below so only the thing actually being tested varies.
    _OK_CAREER_SKATER = {
        "status": "ok",
        "prior_seasons_included": [20232024, 20242025, 20252026],
        "prior_games": 240,
        "baselines": {
            "points_per_60": {"value": 2.0, "numerator_sum": 400.0, "denominator_sum": 720000.0},
        },
    }
    _POWERED_SEASON_NOISE = NoiseEstimate(se=0.3, has_power=True)

    def test_not_applicable_for_puck_management_category(self) -> None:
        result = classify_career_direction(
            category="puck_management",
            stat_key="giveaway_takeaway_diff",
            spec=None,
            season_value=1.0,
            season_noise=self._POWERED_SEASON_NOISE,
            career_doc=self._OK_CAREER_SKATER,
        )
        assert result.status == "not_applicable"
        assert result.direction is None

    def test_missing_career_doc_is_no_data(self) -> None:
        result = classify_career_direction(
            category="production",
            stat_key="points_per_60",
            spec=SKATER_RATE_SPECS["points_per_60"],
            season_value=2.0,
            season_noise=self._POWERED_SEASON_NOISE,
            career_doc=None,
        )
        assert result.status == "no_data"

    def test_career_doc_no_prior_seasons_passes_through(self) -> None:
        result = classify_career_direction(
            category="production",
            stat_key="points_per_60",
            spec=SKATER_RATE_SPECS["points_per_60"],
            season_value=2.0,
            season_noise=self._POWERED_SEASON_NOISE,
            career_doc={"status": "no_prior_seasons"},
        )
        assert result.status == "no_prior_seasons"
        assert result.direction is None
        assert result.direction_label == NO_PRIOR_SEASONS_LABEL

    def test_career_doc_not_enough_career_data_passes_through(self) -> None:
        result = classify_career_direction(
            category="production",
            stat_key="points_per_60",
            spec=SKATER_RATE_SPECS["points_per_60"],
            season_value=2.0,
            season_noise=self._POWERED_SEASON_NOISE,
            career_doc={"status": "not_enough_career_data"},
        )
        assert result.status == "not_enough_career_data"
        assert result.direction_label == NOT_ENOUGH_CAREER_DATA_LABEL

    def test_missing_season_value_is_no_data(self) -> None:
        result = classify_career_direction(
            category="production",
            stat_key="points_per_60",
            spec=SKATER_RATE_SPECS["points_per_60"],
            season_value=None,
            season_noise=self._POWERED_SEASON_NOISE,
            career_doc=self._OK_CAREER_SKATER,
        )
        assert result.status == "no_data"

    def test_missing_season_noise_is_no_data(self) -> None:
        result = classify_career_direction(
            category="production",
            stat_key="points_per_60",
            spec=SKATER_RATE_SPECS["points_per_60"],
            season_value=2.0,
            season_noise=None,
            career_doc=self._OK_CAREER_SKATER,
        )
        assert result.status == "no_data"

    def test_baseline_missing_for_this_stat_key_is_no_data(self) -> None:
        result = classify_career_direction(
            category="activity",
            stat_key="hits_per_60",  # not in _OK_CAREER_SKATER's baselines
            spec=SKATER_RATE_SPECS["hits_per_60"],
            season_value=5.0,
            season_noise=self._POWERED_SEASON_NOISE,
            career_doc=self._OK_CAREER_SKATER,
        )
        assert result.status == "no_data"

    def test_season_side_lacking_power_gives_insufficient_power(self) -> None:
        # Season noise says has_power=False even though the career side
        # is a big, powered sample -- the weaker side should still win.
        weak_season_noise = NoiseEstimate(se=1.0, has_power=False)
        result = classify_career_direction(
            category="production",
            stat_key="points_per_60",
            spec=SKATER_RATE_SPECS["points_per_60"],
            season_value=2.0,
            season_noise=weak_season_noise,
            career_doc=self._OK_CAREER_SKATER,
        )
        assert result.status == "insufficient_power"
        assert result.direction_label == career_too_few_events_label("nhl")
        assert result.reason == "season_thin"

    def test_career_side_lacking_power_gives_insufficient_power(self) -> None:
        # Career GP/TOI clears the minimum-sample gate, but the actual
        # event count for THIS stat is tiny -- the real-world case is a
        # long, quiet, low-event-rate career (e.g. an enforcer with
        # single-digit career points over 200+ games).
        low_event_career = {
            "status": "ok",
            "prior_seasons_included": [20232024],
            "prior_games": 200,
            "baselines": {
                "points_per_60": {"value": 0.05, "numerator_sum": 2.0, "denominator_sum": 720000.0},
            },
        }
        result = classify_career_direction(
            category="production",
            stat_key="points_per_60",
            spec=SKATER_RATE_SPECS["points_per_60"],
            season_value=2.0,
            season_noise=self._POWERED_SEASON_NOISE,
            career_doc=low_event_career,
        )
        assert result.status == "insufficient_power"
        assert result.reason == "career_thin"

    def test_both_sides_lacking_power_gives_reason_both(self) -> None:
        weak_season_noise = NoiseEstimate(se=1.0, has_power=False)
        low_event_career = {
            "status": "ok",
            "prior_seasons_included": [20232024],
            "prior_games": 200,
            "baselines": {
                "points_per_60": {"value": 0.05, "numerator_sum": 2.0, "denominator_sum": 720000.0},
            },
        }
        result = classify_career_direction(
            category="production",
            stat_key="points_per_60",
            spec=SKATER_RATE_SPECS["points_per_60"],
            season_value=2.0,
            season_noise=weak_season_noise,
            career_doc=low_event_career,
        )
        assert result.status == "insufficient_power"
        assert result.reason == "both"

    def test_short_career_combines_both_standard_errors_not_just_seasons(self) -> None:
        # The explicit "short career" case: a thin current season (high
        # own noise) compared against a much bigger but still-finite
        # career baseline (smaller, but non-negligible, noise). Both
        # must be combined -- this test would wrongly call a direction
        # if the career side's own noise were ignored.
        from wingdex_pipeline.metrics.trend import noise_estimate_from_sums

        spec = SKATER_RATE_SPECS["points_per_60"]
        # Current season: 8 points over 10 games at 1000s/game -> 36
        # points/60. Thin, noisy sample.
        season_noise = noise_estimate_from_sums(8.0, 10000.0, spec)
        season_value = 8.0 / (10000.0 / 3600.0)
        # Career: a real, qualifying baseline, but not infinitely
        # precise -- 100 points over 200,000s.
        career_doc = {
            "status": "ok",
            "prior_seasons_included": [20232024, 20242025],
            "prior_games": 150,
            "baselines": {
                "points_per_60": {"value": 1.8, "numerator_sum": 100.0, "denominator_sum": 200000.0},
            },
        }
        career_noise = noise_estimate_from_sums(100.0, 200000.0, spec)
        combined_se = (season_noise.se**2 + career_noise.se**2) ** 0.5
        gap = season_value - 1.8

        result = classify_career_direction(
            category="production",
            stat_key="points_per_60",
            spec=spec,
            season_value=season_value,
            season_noise=season_noise,
            career_doc=career_doc,
        )
        from wingdex_pipeline.metrics.trend import NOISE_THRESHOLD_SE_MULTIPLIER

        if gap > NOISE_THRESHOLD_SE_MULTIPLIER * combined_se:
            assert result.status == "ok"
            assert result.direction == "up"
        elif gap < -NOISE_THRESHOLD_SE_MULTIPLIER * combined_se:
            assert result.status == "ok"
            assert result.direction == "down"
        else:
            assert result.status in ("ok", "insufficient_power")
            if result.status == "ok":
                assert result.direction == "no_clear_change"

    def test_direction_up_above_career_norm(self) -> None:
        result = classify_career_direction(
            category="production",
            stat_key="points_per_60",
            spec=SKATER_RATE_SPECS["points_per_60"],
            season_value=10.0,  # way above the 2.0 career baseline
            season_noise=self._POWERED_SEASON_NOISE,
            career_doc=self._OK_CAREER_SKATER,
        )
        assert result.status == "ok"
        assert result.direction == "up"
        assert result.direction_label == "above his career norm"

    # Pronoun fix (2026-12-23): the PWHL (Detroit Clutch) is a women's
    # league -- "his career norm" is wrong for it. Currently dormant in
    # the real pipeline (capabilities.career is False for the PWHL, so
    # this path isn't reached yet for a real PWHL player -- see
    # player_metrics.py's career_ok branch), but classify_career_
    # direction itself must get this right the moment it's called with
    # league="pwhl", whenever PWHL career support ships.
    def test_pwhl_career_direction_uses_her_never_his(self) -> None:
        result = classify_career_direction(
            category="production",
            stat_key="points_per_60",
            spec=SKATER_RATE_SPECS["points_per_60"],
            season_value=10.0,
            season_noise=self._POWERED_SEASON_NOISE,
            career_doc=self._OK_CAREER_SKATER,
            league="pwhl",
        )
        assert result.status == "ok"
        assert result.direction == "up"
        assert result.direction_label == "above her career norm"
        assert "his" not in result.direction_label

    def test_direction_down_below_career_norm(self) -> None:
        result = classify_career_direction(
            category="production",
            stat_key="points_per_60",
            spec=SKATER_RATE_SPECS["points_per_60"],
            season_value=0.1,  # way below the 2.0 career baseline
            season_noise=self._POWERED_SEASON_NOISE,
            career_doc=self._OK_CAREER_SKATER,
        )
        assert result.status == "ok"
        assert result.direction == "down"
        assert result.direction_label == "below his career norm"

    def test_small_gap_within_noise_is_no_clear_change(self) -> None:
        result = classify_career_direction(
            category="production",
            stat_key="points_per_60",
            spec=SKATER_RATE_SPECS["points_per_60"],
            season_value=2.01,  # essentially the same as the 2.0 baseline
            season_noise=self._POWERED_SEASON_NOISE,
            career_doc=self._OK_CAREER_SKATER,
        )
        assert result.status == "ok"
        assert result.direction == "no_clear_change"
        assert result.direction_label == "in line with his career norm"

    def test_activity_category_uses_more_less_active_wording(self) -> None:
        career_doc = {
            "status": "ok",
            "prior_seasons_included": [20252026],
            "prior_games": 200,
            "baselines": {
                "hits_per_60": {"value": 3.0, "numerator_sum": 1000.0, "denominator_sum": 720000.0},
            },
        }
        result = classify_career_direction(
            category="activity",
            stat_key="hits_per_60",
            spec=SKATER_RATE_SPECS["hits_per_60"],
            season_value=10.0,
            season_noise=self._POWERED_SEASON_NOISE,
            career_doc=career_doc,
        )
        assert result.status == "ok"
        assert result.direction == "up"
        assert result.direction_label == "more active than his career norm"

    def test_goalie_gaa_direction_describes_the_number_not_a_verdict(self) -> None:
        # Same "describe the number, never a judgment" principle as
        # trend.py's DIRECTION_LABELS -- "above his career norm" for a
        # higher GAA is a true, neutral statement regardless of GAA
        # being lower-is-better; this module never flips wording based
        # on higher_is_better, same as trend.py.
        career_doc = {
            "status": "ok",
            "prior_seasons_included": [20252026],
            "prior_games": 60,
            "baselines": {
                "gaa": {"value": 2.5, "numerator_sum": 150.0, "denominator_sum": 1_296_000.0},
            },
        }
        result = classify_career_direction(
            category="goaltending",
            stat_key="gaa",
            spec=GOALIE_RATE_SPECS["gaa"],
            season_value=4.0,
            season_noise=self._POWERED_SEASON_NOISE,
            career_doc=career_doc,
        )
        assert result.status == "ok"
        assert result.direction == "up"
        assert result.direction_label == "above his career norm"


# Pronoun fix (2026-12-23): direct unit coverage on the two helper
# functions themselves, independent of classify_career_direction's own
# branching -- see docs/METRICS.md and career.py's _POSSESSIVE_PRONOUN
# note.
class TestCareerPronouns:
    def test_career_direction_labels_defaults_to_his_for_an_unknown_league(self) -> None:
        # league_config.py already validates league is "nhl"/"pwhl"
        # before any of this runs -- this is defense in depth, not a
        # real third league, so it falls back to "his" rather than
        # raising.
        labels = career_direction_labels("made_up_league")
        assert labels["production"]["up"] == "above his career norm"

    def test_career_direction_labels_nhl_uses_his(self) -> None:
        labels = career_direction_labels("nhl")
        assert labels["production"]["up"] == "above his career norm"
        assert labels["production"]["down"] == "below his career norm"
        assert labels["production"]["no_clear_change"] == "in line with his career norm"
        assert labels["activity"]["up"] == "more active than his career norm"
        assert labels["activity"]["down"] == "less active than his career norm"

    def test_career_direction_labels_pwhl_uses_her(self) -> None:
        labels = career_direction_labels("pwhl")
        assert labels["production"]["up"] == "above her career norm"
        assert labels["production"]["down"] == "below her career norm"
        assert labels["production"]["no_clear_change"] == "in line with her career norm"
        assert labels["activity"]["up"] == "more active than her career norm"
        assert labels["activity"]["down"] == "less active than her career norm"
        for category in labels.values():
            for text in category.values():
                assert "his" not in text

    def test_career_too_few_events_label_by_league(self) -> None:
        assert career_too_few_events_label("nhl") == "too few events to compare to his career"
        assert career_too_few_events_label("pwhl") == "too few events to compare to her career"


class TestEnsureCareerBaselines:
    def test_writes_and_validates_a_new_skater_baseline(self, tmp_data_dir: Path) -> None:
        class StubSource:
            def get_skater_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                return _fetched(
                    [_agg_summary_row(player_id, games_played=82, toi_per_game=1000.0, points=60, shots=150)]
                )

            def get_skater_realtime_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                return _fetched(
                    [_agg_realtime_row(player_id, hits=40, blocked_shots=20)],
                    endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
                )

            def get_goalie_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("not a goalie")

        result = ensure_career_baselines(
            StubSource(),
            skater_player_ids=[100],
            goalie_player_ids=[],
            name_by_player_id={100: "Test Player"},
            current_season=CURRENT_SEASON,
            fetched_at="2026-12-16T00:00:00+00:00",
        )
        assert result.docs[100]["status"] == "ok"
        assert result.failed_player_ids == []
        assert career_doc_path("nhl", CURRENT_SEASON, 100).exists()

    def test_existing_file_is_never_refetched(self, tmp_data_dir: Path) -> None:
        path = career_doc_path("nhl", CURRENT_SEASON, 200)
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = {
            "schema_version": CURRENT_SCHEMA_VERSION,
            "league": "nhl",
            "player_id": 200,
            "role": "skater",
            "current_season_excluded": CURRENT_SEASON,
            "prior_seasons_included": [20252026],
            "status": "ok",
            "prior_games": 82,
            "prior_toi_seconds": 70000,
            "prior_shots_against": None,
            "baselines": {
                "points_per_60": {"value": 2.0, "numerator_sum": 100.0, "denominator_sum": 180000.0}
            },
            "sources": [
                {
                    "report": "skater_summary",
                    "source_endpoint": "https://api.nhle.com/stats/rest/en/skater/summary",
                    "fetched_at": "2026-01-01T00:00:00+00:00",
                    "raw_response_hash": "0" * 64,
                }
            ],
            "generated_at": "2026-01-01T00:00:00+00:00",
        }
        with path.open("w", encoding="utf-8") as f:
            json.dump(existing, f)

        class ExplodingSource:
            def get_skater_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("should never be called for an already-fetched player")

            def get_skater_realtime_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("should never be called for an already-fetched player")

            def get_goalie_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("should never be called for an already-fetched player")

        result = ensure_career_baselines(
            ExplodingSource(),
            skater_player_ids=[200],
            goalie_player_ids=[],
            name_by_player_id={200: "Existing Player"},
            current_season=CURRENT_SEASON,
            fetched_at="2026-12-16T00:00:00+00:00",
        )
        assert result.docs[200]["generated_at"] == "2026-01-01T00:00:00+00:00"
        assert result.failed_player_ids == []

    def test_existing_file_with_stale_schema_version_is_refetched(self, tmp_data_dir: Path) -> None:
        # The flip side of "never refetch an existing file": a file
        # written under an OLDER schema_version (e.g. from before the
        # hits_blocks_per_60 split -- see wingdex_pipeline/schema_version.py)
        # must be treated exactly like a missing file, not silently
        # reused with stale baseline keys.
        path = career_doc_path("nhl", CURRENT_SEASON, 250)
        path.parent.mkdir(parents=True, exist_ok=True)
        stale = {
            "schema_version": CURRENT_SCHEMA_VERSION - 1,
            "league": "nhl",
            "player_id": 250,
            "role": "skater",
            "current_season_excluded": CURRENT_SEASON,
            "prior_seasons_included": [20252026],
            "status": "ok",
            "prior_games": 82,
            "prior_toi_seconds": 70000,
            "prior_shots_against": None,
            "baselines": {
                "points_per_60": {"value": 2.0, "numerator_sum": 100.0, "denominator_sum": 180000.0}
            },
            "sources": [
                {
                    "report": "skater_summary",
                    "source_endpoint": "https://api.nhle.com/stats/rest/en/skater/summary",
                    "fetched_at": "2026-01-01T00:00:00+00:00",
                    "raw_response_hash": "0" * 64,
                }
            ],
            "generated_at": "2026-01-01T00:00:00+00:00",
        }
        with path.open("w", encoding="utf-8") as f:
            json.dump(stale, f)

        class StubSource:
            def get_skater_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                return _fetched(
                    [_agg_summary_row(player_id, games_played=82, toi_per_game=1000.0, points=60, shots=150)]
                )

            def get_skater_realtime_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                return _fetched(
                    [_agg_realtime_row(player_id, hits=40, blocked_shots=20)],
                    endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
                )

            def get_goalie_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("not a goalie")

        result = ensure_career_baselines(
            StubSource(),
            skater_player_ids=[250],
            goalie_player_ids=[],
            name_by_player_id={250: "Stale Schema Player"},
            current_season=CURRENT_SEASON,
            fetched_at="2026-12-17T00:00:00+00:00",
        )
        assert result.docs[250]["schema_version"] == CURRENT_SCHEMA_VERSION
        assert result.docs[250]["generated_at"] == "2026-12-17T00:00:00+00:00"  # refetched, not reused

    def test_baseline_as_of_one_season_is_rebuilt_when_season_rolls_over(self, tmp_data_dir: Path) -> None:
        # Owner-approved amendment: a career baseline is immutable only
        # WITHIN a season (see career_dir's docstring). Once 20262027
        # finishes and a new season (20272028) starts, last season's
        # baseline excluded 20262027 as "in progress" -- that's now
        # wrong, so the player must be rebuilt fresh under the new
        # season's directory rather than silently reusing the stale
        # file keyed under the old one.
        class CountingSource:
            def __init__(self) -> None:
                self.calls = 0

            def get_skater_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                self.calls += 1
                return _fetched(
                    [_agg_summary_row(player_id, games_played=82, toi_per_game=1000.0, points=60, shots=150)]
                )

            def get_skater_realtime_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                return _fetched(
                    [_agg_realtime_row(player_id, hits=40, blocked_shots=20)],
                    endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
                )

            def get_goalie_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("not a goalie")

        source = CountingSource()
        ensure_career_baselines(
            source,
            skater_player_ids=[400],
            goalie_player_ids=[],
            name_by_player_id={400: "Rollover Player"},
            current_season="20262027",
            fetched_at="2026-12-16T00:00:00+00:00",
        )
        assert source.calls == 1
        assert career_doc_path("nhl", "20262027", 400).exists()
        assert (
            20262027
            not in (json.loads(career_doc_path("nhl", "20262027", 400).read_text())["prior_seasons_included"])
        )

        result = ensure_career_baselines(
            source,
            skater_player_ids=[400],
            goalie_player_ids=[],
            name_by_player_id={400: "Rollover Player"},
            current_season="20272028",
            fetched_at="2027-10-08T00:00:00+00:00",
        )
        assert source.calls == 2  # fetched again -- not reused from the old season's file
        assert career_doc_path("nhl", "20272028", 400).exists()
        assert result.docs[400]["generated_at"] == "2027-10-08T00:00:00+00:00"
        # Last season's snapshot is left alone, not deleted (regenerable,
        # gitignored, never committed -- see career_dir's docstring).
        assert career_doc_path("nhl", "20262027", 400).exists()


def _ok_skater_fetch(player_id: int) -> tuple[FetchedStatsRows, FetchedStatsRows]:
    return (
        _fetched([_agg_summary_row(player_id, games_played=82, toi_per_game=1000.0, points=60, shots=150)]),
        _fetched(
            [_agg_realtime_row(player_id, hits=40, blocked_shots=20)],
            endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
        ),
    )


class TestEnsureCareerBaselinesNonBlockingFetchFailures:
    """Owner-approved design (2026-12-17 review, modeled on the real
    docs/DATA-SOURCES.md 1.9.3 incident): a per-player FETCH failure
    (network/API) is non-blocking -- it's recorded in
    CareerBaselinesResult.failed_player_ids and the run continues to the
    NEXT player, never raising. Only "couldn't get the data" degrades
    like this; see TestEnsureCareerBaselinesFailClosedOnBadData below for
    the other half (a response we DID get, but that's wrong/corrupt,
    still fails closed).
    """

    def test_a_single_players_fetch_failure_does_not_block_the_others(self, tmp_data_dir: Path) -> None:
        class FailsOnOnePlayerSource:
            def get_skater_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                if player_id == 501:
                    raise RuntimeError("simulated upstream failure for player 501")
                return _ok_skater_fetch(player_id)[0]

            def get_skater_realtime_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                return _ok_skater_fetch(player_id)[1]

            def get_goalie_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("not a goalie")

        result = ensure_career_baselines(
            FailsOnOnePlayerSource(),
            skater_player_ids=[500, 501, 502],
            goalie_player_ids=[],
            name_by_player_id={500: "Player 500", 501: "Player 501", 502: "Player 502"},
            current_season=CURRENT_SEASON,
            fetched_at="2026-12-16T00:00:00+00:00",
        )

        # No exception -- the run completes and publishes everyone it can.
        assert result.failed_player_ids == [501]
        assert set(result.docs) == {500, 502}
        # 500 and 502 (the loop does NOT stop at the first failure) both
        # got real, valid, written files.
        for player_id in (500, 502):
            assert career_doc_path("nhl", CURRENT_SEASON, player_id).exists()
            written = json.loads(career_doc_path("nhl", CURRENT_SEASON, player_id).read_text())
            assert written["status"] == "ok"
        # 501 (the failure) has no file at all -- not a corrupt partial one.
        assert not career_doc_path("nhl", CURRENT_SEASON, 501).exists()

    def test_circuit_breaker_stops_spending_live_calls_once_something_is_systemically_broken(
        self, tmp_data_dir: Path
    ) -> None:
        # Models the real 2026-12-17 incident: EVERY player's career
        # fetch fails the same way (a non-retryable 400, here simulated
        # as a plain exception). Without a breaker, this would cost one
        # live call per new player, every run, for no benefit. With it,
        # calls stop after CAREER_FETCH_CIRCUIT_BREAKER_THRESHOLD
        # consecutive failures.
        class AlwaysFailsSource:
            def __init__(self) -> None:
                self.call_count = 0

            def get_skater_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                self.call_count += 1
                raise RuntimeError("simulated systemic failure (e.g. a 400 from stats/rest)")

            def get_skater_realtime_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("summary fails first; realtime should never be reached")

            def get_goalie_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("not a goalie")

        source = AlwaysFailsSource()
        player_ids = list(range(600, 610))  # 10 players, well past the threshold
        result = ensure_career_baselines(
            source,
            skater_player_ids=player_ids,
            goalie_player_ids=[],
            name_by_player_id={pid: f"Player {pid}" for pid in player_ids},
            current_season=CURRENT_SEASON,
            fetched_at="2026-12-16T00:00:00+00:00",
        )

        # Every player ends up marked failed (none has a baseline)...
        assert result.failed_player_ids == player_ids
        assert result.docs == {}
        # ...but the source was only actually CALLED up through the
        # breaker threshold, not once per player.
        assert source.call_count == CAREER_FETCH_CIRCUIT_BREAKER_THRESHOLD

    def test_circuit_breaker_is_shared_across_skaters_and_goalies(self, tmp_data_dir: Path) -> None:
        # The breaker trips on the skaters and must carry over into the
        # goalie loop too -- a systemically broken host doesn't care
        # which report family it's asked for.
        class AlwaysFailsSource:
            def __init__(self) -> None:
                self.goalie_call_count = 0

            def get_skater_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise RuntimeError("simulated systemic failure")

            def get_skater_realtime_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("summary fails first")

            def get_goalie_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                self.goalie_call_count += 1
                raise RuntimeError("should not even be reached once breaker is open")

        source = AlwaysFailsSource()
        result = ensure_career_baselines(
            source,
            skater_player_ids=[700, 701, 702],
            goalie_player_ids=[800, 801],
            name_by_player_id={
                700: "Player 700",
                701: "Player 701",
                702: "Player 702",
                800: "Goalie 800",
                801: "Goalie 801",
            },
            current_season=CURRENT_SEASON,
            fetched_at="2026-12-16T00:00:00+00:00",
        )
        assert set(result.failed_player_ids) == {700, 701, 702, 800, 801}
        # The breaker already opened during the skaters (3 consecutive
        # failures, matching CAREER_FETCH_CIRCUIT_BREAKER_THRESHOLD), so
        # neither goalie ever reaches the source at all.
        assert source.goalie_call_count == 0

    def test_player_with_existing_baseline_is_unaffected_by_another_players_failure(
        self, tmp_data_dir: Path
    ) -> None:
        # The "keep existing good data" guarantee: player 900 already
        # has a valid, current-schema baseline on disk. Player 901's
        # fetch fails this run. 900 must come back exactly as it was --
        # never refetched, never marked failed, never touched -- and the
        # run still succeeds for everyone else.
        existing_path = career_doc_path("nhl", CURRENT_SEASON, 900)
        existing_path.parent.mkdir(parents=True, exist_ok=True)
        existing_doc = {
            "schema_version": CURRENT_SCHEMA_VERSION,
            "league": "nhl",
            "player_id": 900,
            "role": "skater",
            "current_season_excluded": CURRENT_SEASON,
            "prior_seasons_included": [20252026],
            "status": "ok",
            "prior_games": 82,
            "prior_toi_seconds": 70000,
            "prior_shots_against": None,
            "baselines": {
                "points_per_60": {"value": 2.0, "numerator_sum": 100.0, "denominator_sum": 180000.0}
            },
            "sources": [
                {
                    "report": "skater_summary",
                    "source_endpoint": "https://api.nhle.com/stats/rest/en/skater/summary",
                    "fetched_at": "2026-01-01T00:00:00+00:00",
                    "raw_response_hash": "0" * 64,
                }
            ],
            "generated_at": "2026-01-01T00:00:00+00:00",
        }
        with existing_path.open("w", encoding="utf-8") as f:
            json.dump(existing_doc, f)

        class FailsOnNewPlayerSource:
            def get_skater_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                if player_id == 900:
                    raise AssertionError("900 already has a file -- must never be fetched")
                raise RuntimeError("simulated upstream failure for player 901")

            def get_skater_realtime_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("900 already has a file -- must never be fetched")

            def get_goalie_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("not a goalie")

        result = ensure_career_baselines(
            FailsOnNewPlayerSource(),
            skater_player_ids=[900, 901],
            goalie_player_ids=[],
            name_by_player_id={900: "Existing Player", 901: "New Player"},
            current_season=CURRENT_SEASON,
            fetched_at="2026-12-16T00:00:00+00:00",
        )

        assert result.docs[900] == existing_doc
        assert 900 not in result.failed_player_ids
        assert result.failed_player_ids == [901]


class TestEnsureCareerBaselinesFailClosedOnBadData:
    """The other half of the design: once a fetch SUCCEEDS, anything
    that goes wrong afterward -- the two reports disagreeing about which
    seasons a player has (build_skater_career_document's own ValueError),
    or a document that fails schema validation -- means we GOT a
    response but it's wrong, changed, or corrupt. That must still fail
    closed (propagate, abort the run), never be swallowed as if it were
    a transient network blip.
    """

    def test_mismatched_summary_and_realtime_seasons_still_raises(self, tmp_data_dir: Path) -> None:
        class MismatchedReportsSource:
            def get_skater_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                return _fetched(
                    [_agg_summary_row(player_id, games_played=82, toi_per_game=800.0, points=40, shots=120)]
                )

            def get_skater_realtime_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                # Deliberately empty -- summary matched this player but
                # realtime didn't, the real shape mismatch
                # build_skater_career_document guards against. (Not a
                # NameFilterMismatchError: that's only raised when a
                # NON-empty response fails to contain our playerId --
                # here realtime's response is genuinely empty.)
                return _fetched([], endpoint="https://api.nhle.com/stats/rest/en/skater/realtime")

            def get_goalie_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("not a goalie")

        with pytest.raises(ValueError, match="skater/realtime"):
            ensure_career_baselines(
                MismatchedReportsSource(),
                skater_player_ids=[1000],
                goalie_player_ids=[],
                name_by_player_id={1000: "Mismatched Player"},
                current_season=CURRENT_SEASON,
                fetched_at="2026-12-16T00:00:00+00:00",
            )
        # Fails closed: no file written for the bad response, and this
        # exception type (ValueError, not caught by the fetch-only
        # except block) propagates all the way out rather than being
        # recorded as a mere "failed_player_ids" entry.
        assert not career_doc_path("nhl", CURRENT_SEASON, 1000).exists()

    def test_name_filter_mismatch_is_non_blocking_like_any_other_fetch_failure(
        self, tmp_data_dir: Path
    ) -> None:
        # Owner-required case (2026-12-18 review): a non-empty response
        # whose rows don't contain our playerId at all (the
        # `likeIgnoreCase "%name%"` substring match found someone else,
        # or found nobody matching) must be treated exactly like any
        # other operational fetch failure -- non-blocking, no baseline
        # written, counted toward the circuit breaker -- NOT a
        # fail-closed/propagating error the way a build-time mismatch
        # is (see test_mismatched_summary_and_realtime_seasons_still_raises
        # above for that other case).
        class WrongPlayerMatchedSource:
            def get_skater_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                # Non-empty, but for a DIFFERENT playerId than requested.
                return _fetched(
                    [_agg_summary_row(999999, games_played=82, toi_per_game=800.0, points=40, shots=120)]
                )

            def get_skater_realtime_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("summary mismatch should be caught before realtime is fetched")

            def get_goalie_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("not a goalie")

        result = ensure_career_baselines(
            WrongPlayerMatchedSource(),
            skater_player_ids=[1002],
            goalie_player_ids=[],
            name_by_player_id={1002: "Common Name"},
            current_season=CURRENT_SEASON,
            fetched_at="2026-12-16T00:00:00+00:00",
        )
        # No exception -- recorded as a non-blocking failure, same as a
        # network error would be.
        assert result.failed_player_ids == [1002]
        assert result.docs == {}
        assert not career_doc_path("nhl", CURRENT_SEASON, 1002).exists()

    def test_a_document_that_fails_schema_validation_still_raises(self, tmp_data_dir: Path) -> None:
        # A successful fetch that somehow produces a document violating
        # its own schema (e.g. a future bug, or a shape change this
        # pipeline's parsing hasn't caught up with) must not be silently
        # treated as "fetch failed" -- it's "got data, but it's wrong."
        class ShapeChangedSource:
            def get_skater_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                # monkeypatch validate_document below to simulate a real
                # schema mismatch without having to construct one from
                # this module's own builder.
                return _fetched(
                    [_agg_summary_row(player_id, games_played=82, toi_per_game=800.0, points=40, shots=120)]
                )

            def get_skater_realtime_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                return _fetched(
                    [_agg_realtime_row(player_id, hits=20, blocked_shots=10)],
                    endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
                )

            def get_goalie_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("not a goalie")

        import wingdex_pipeline.metrics.career as career_module

        def _always_fails_validation(instance: dict, schema_filename: str) -> None:
            raise SchemaValidationError(f"{schema_filename}: simulated validation failure")

        original = career_module.validate_document
        career_module.validate_document = _always_fails_validation
        try:
            with pytest.raises(SchemaValidationError):
                ensure_career_baselines(
                    ShapeChangedSource(),
                    skater_player_ids=[1001],
                    goalie_player_ids=[],
                    name_by_player_id={1001: "Shape Changed Player"},
                    current_season=CURRENT_SEASON,
                    fetched_at="2026-12-16T00:00:00+00:00",
                )
        finally:
            career_module.validate_document = original
        assert not career_doc_path("nhl", CURRENT_SEASON, 1001).exists()


class TestLoadExistingCareerBaselines:
    def test_missing_directory_returns_empty_dict(self, tmp_data_dir: Path) -> None:
        assert load_existing_career_baselines("nhl", as_of_season=CURRENT_SEASON) == {}

    def test_loads_every_written_file_keyed_by_player_id(self, tmp_data_dir: Path) -> None:
        class StubSource:
            def get_skater_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                return _fetched(
                    [_agg_summary_row(player_id, games_played=82, toi_per_game=1000.0, points=60, shots=150)]
                )

            def get_skater_realtime_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                return _fetched(
                    [_agg_realtime_row(player_id, hits=40, blocked_shots=20)],
                    endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
                )

            def get_goalie_summary_rows_for_player(
                self, player_id: int, name: str, *, season_lo: str, season_hi: str
            ) -> FetchedStatsRows:
                raise AssertionError("not a goalie")

        ensure_career_baselines(
            StubSource(),
            skater_player_ids=[301, 302],
            goalie_player_ids=[],
            name_by_player_id={301: "Player 301", 302: "Player 302"},
            current_season=CURRENT_SEASON,
            fetched_at="2026-12-16T00:00:00+00:00",
        )
        loaded = load_existing_career_baselines("nhl", as_of_season=CURRENT_SEASON)
        assert set(loaded) == {301, 302}
