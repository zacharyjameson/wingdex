from __future__ import annotations

import json
from pathlib import Path

import pytest

from wingdex_pipeline.io_paths import career_doc_path
from wingdex_pipeline.metrics.career import (
    CAREER_MIN_PRIOR_GAMES,
    CAREER_MIN_PRIOR_SHOTS_AGAINST,
    CAREER_MIN_PRIOR_TOI_SECONDS,
    CAREER_TOO_FEW_EVENTS_LABEL,
    NO_PRIOR_SEASONS_LABEL,
    NOT_ENOUGH_CAREER_DATA_LABEL,
    build_goalie_career_document,
    build_skater_career_document,
    classify_career_direction,
    ensure_career_baselines,
    load_existing_career_baselines,
)
from wingdex_pipeline.metrics.rates import GOALIE_RATE_SPECS, SKATER_RATE_SPECS
from wingdex_pipeline.metrics.trend import NoiseEstimate
from wingdex_pipeline.sources.nhl import FetchedStatsRows

CURRENT_SEASON = "20262027"


def _skater_summary_row(
    season_id: int, *, games_played: int, toi_per_game: float, points: int, shots: int, team: str = "DET"
) -> dict:
    return {
        "seasonId": season_id,
        "gamesPlayed": games_played,
        "timeOnIcePerGame": toi_per_game,
        "points": points,
        "shots": shots,
        "teamAbbrevs": team,
    }


def _skater_realtime_row(season_id: int, *, hits: int, blocked_shots: int) -> dict:
    return {"seasonId": season_id, "hits": hits, "blockedShots": blocked_shots}


def _goalie_summary_row(
    season_id: int,
    *,
    games_played: int,
    toi_seconds: int,
    shots_against: int,
    saves: int,
    goals_against: int,
    team: str = "DET",
) -> dict:
    return {
        "seasonId": season_id,
        "gamesPlayed": games_played,
        "timeOnIce": toi_seconds,
        "shotsAgainst": shots_against,
        "saves": saves,
        "goalsAgainst": goals_against,
        "teamAbbrevs": team,
    }


def _fetched(
    rows: list[dict], *, endpoint: str = "https://api.nhle.com/stats/rest/en/skater/summary"
) -> FetchedStatsRows:
    return FetchedStatsRows(
        rows=rows, raw_bytes=json.dumps(rows).encode("utf-8"), source_endpoint=endpoint, rows_truncated=False
    )


class TestBuildSkaterCareerDocument:
    def test_qualifying_career_gets_ok_status_and_ratio_of_sums_baseline(self) -> None:
        # Two prior seasons, well above both thresholds: 90 GP, 90*1200s
        # = 108000s TOI. 50 prior points over 108000s TOI -> points/60
        # = 50 / (108000/3600) = 50/30 = 1.6667.
        summary = _fetched(
            [
                _skater_summary_row(20242025, games_played=45, toi_per_game=1200.0, points=25, shots=60),
                _skater_summary_row(20252026, games_played=45, toi_per_game=1200.0, points=25, shots=60),
                _skater_summary_row(
                    int(CURRENT_SEASON), games_played=10, toi_per_game=1200.0, points=20, shots=15
                ),
            ]
        )
        realtime = _fetched(
            [
                _skater_realtime_row(20242025, hits=10, blocked_shots=5),
                _skater_realtime_row(20252026, hits=10, blocked_shots=5),
                _skater_realtime_row(int(CURRENT_SEASON), hits=3, blocked_shots=1),
            ],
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
        assert doc["prior_seasons_included"] == [20242025, 20252026]
        assert int(CURRENT_SEASON) not in doc["prior_seasons_included"]
        points_baseline = doc["baselines"]["points_per_60"]
        assert points_baseline["value"] == round(50 / 30, 3)
        assert points_baseline["numerator_sum"] == 50
        assert points_baseline["denominator_sum"] == 108000
        assert len(doc["sources"]) == 2
        assert all(len(s["raw_response_hash"]) == 64 for s in doc["sources"])

    def test_short_career_below_both_thresholds_is_not_enough_career_data(self) -> None:
        # 40 GP and ~30000s TOI -- below both CAREER_MIN_PRIOR_GAMES (82)
        # and CAREER_MIN_PRIOR_TOI_SECONDS (60000), the explicit "short
        # career" case the owner asked for.
        summary = _fetched(
            [_skater_summary_row(20252026, games_played=40, toi_per_game=750.0, points=10, shots=30)]
        )
        realtime = _fetched(
            [_skater_realtime_row(20252026, hits=5, blocked_shots=2)],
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
        summary = _fetched(
            [_skater_summary_row(20252026, games_played=90, toi_per_game=600.0, points=10, shots=30)]
        )
        realtime = _fetched(
            [_skater_realtime_row(20252026, hits=5, blocked_shots=2)],
            endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
        )
        doc = build_skater_career_document(
            summary, realtime, league="nhl", player_id=3, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["prior_games"] == 90
        assert doc["prior_toi_seconds"] == 54000
        assert doc["status"] == "not_enough_career_data"

    def test_zero_prior_rows_is_no_prior_seasons(self) -> None:
        summary = _fetched(
            [
                _skater_summary_row(
                    int(CURRENT_SEASON), games_played=10, toi_per_game=900.0, points=5, shots=10
                )
            ]
        )
        realtime = _fetched(
            [_skater_realtime_row(int(CURRENT_SEASON), hits=2, blocked_shots=1)],
            endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
        )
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
                _skater_summary_row(
                    20252026,
                    games_played=CAREER_MIN_PRIOR_GAMES,
                    toi_per_game=toi_per_game,
                    points=50,
                    shots=100,
                )
            ]
        )
        realtime = _fetched(
            [_skater_realtime_row(20252026, hits=20, blocked_shots=10)],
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
                _skater_summary_row(
                    20252026,
                    games_played=CAREER_MIN_PRIOR_GAMES,
                    toi_per_game=toi_per_game,
                    points=50,
                    shots=100,
                )
            ]
        )
        realtime = _fetched(
            [_skater_realtime_row(20252026, hits=20, blocked_shots=10)],
            endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
        )
        doc = build_skater_career_document(
            summary, realtime, league="nhl", player_id=6, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["prior_toi_seconds"] == CAREER_MIN_PRIOR_TOI_SECONDS - 1
        assert doc["status"] == "not_enough_career_data"

    def test_multi_team_season_row_sums_fine_without_special_handling(self) -> None:
        # The API already combines a mid-career-trade season into one
        # row with totals across both teams (confirmed live -- see
        # docs/DATA-SOURCES.md 1.8) -- the comma-joined team string
        # itself is never inspected here, same as the league-wide peer
        # table.
        summary = _fetched(
            [
                _skater_summary_row(
                    20252026, games_played=82, toi_per_game=800.0, points=40, shots=120, team="MTL,DET"
                )
            ]
        )
        realtime = _fetched(
            [_skater_realtime_row(20252026, hits=30, blocked_shots=10)],
            endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
        )
        doc = build_skater_career_document(
            summary, realtime, league="nhl", player_id=7, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["status"] == "ok"
        assert doc["prior_games"] == 82

    def test_season_present_in_summary_but_missing_from_realtime_raises(self) -> None:
        summary = _fetched(
            [_skater_summary_row(20252026, games_played=82, toi_per_game=800.0, points=40, shots=120)]
        )
        realtime = _fetched([], endpoint="https://api.nhle.com/stats/rest/en/skater/realtime")
        with pytest.raises(ValueError, match="skater/realtime"):
            build_skater_career_document(
                summary, realtime, league="nhl", player_id=8, current_season=CURRENT_SEASON, fetched_at="now"
            )


class TestBuildGoalieCareerDocument:
    def test_qualifying_career_gets_ok_status(self) -> None:
        summary = _fetched(
            [
                _goalie_summary_row(
                    20242025,
                    games_played=40,
                    toi_seconds=80000,
                    shots_against=1200,
                    saves=1100,
                    goals_against=100,
                ),
                _goalie_summary_row(
                    int(CURRENT_SEASON),
                    games_played=5,
                    toi_seconds=9000,
                    shots_against=150,
                    saves=140,
                    goals_against=10,
                ),
            ],
            endpoint="https://api.nhle.com/stats/rest/en/goalie/summary",
        )
        doc = build_goalie_career_document(
            summary, league="nhl", player_id=10, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["status"] == "ok"
        assert doc["prior_shots_against"] == 1200
        assert doc["baselines"]["save_pct"]["value"] == round(1100 / 1200, 3)

    def test_exactly_at_shots_against_threshold_is_ok(self) -> None:
        summary = _fetched(
            [
                _goalie_summary_row(
                    20242025,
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
                _goalie_summary_row(
                    20242025,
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
        summary = _fetched(
            [
                _goalie_summary_row(
                    int(CURRENT_SEASON),
                    games_played=5,
                    toi_seconds=9000,
                    shots_against=150,
                    saves=140,
                    goals_against=10,
                )
            ],
            endpoint="https://api.nhle.com/stats/rest/en/goalie/summary",
        )
        doc = build_goalie_career_document(
            summary, league="nhl", player_id=13, current_season=CURRENT_SEASON, fetched_at="now"
        )
        assert doc["status"] == "no_prior_seasons"
        assert doc["prior_shots_against"] == 0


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
            stat_key="hits_blocks_per_60",  # not in _OK_CAREER_SKATER's baselines
            spec=SKATER_RATE_SPECS["hits_blocks_per_60"],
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
        assert result.direction_label == CAREER_TOO_FEW_EVENTS_LABEL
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
                "hits_blocks_per_60": {"value": 3.0, "numerator_sum": 1000.0, "denominator_sum": 720000.0},
            },
        }
        result = classify_career_direction(
            category="activity",
            stat_key="hits_blocks_per_60",
            spec=SKATER_RATE_SPECS["hits_blocks_per_60"],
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


class TestEnsureCareerBaselines:
    def test_writes_and_validates_a_new_skater_baseline(self, tmp_data_dir: Path) -> None:
        class StubSource:
            def get_skater_summary_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                return _fetched(
                    [
                        _skater_summary_row(
                            20252026, games_played=82, toi_per_game=1000.0, points=60, shots=150
                        )
                    ]
                )

            def get_skater_realtime_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                return _fetched(
                    [_skater_realtime_row(20252026, hits=40, blocked_shots=20)],
                    endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
                )

            def get_goalie_summary_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                raise AssertionError("not a goalie")

        docs = ensure_career_baselines(
            StubSource(),
            skater_player_ids=[100],
            goalie_player_ids=[],
            current_season=CURRENT_SEASON,
            fetched_at="2026-12-16T00:00:00+00:00",
        )
        assert docs[100]["status"] == "ok"
        assert career_doc_path("nhl", CURRENT_SEASON, 100).exists()

    def test_existing_file_is_never_refetched(self, tmp_data_dir: Path) -> None:
        path = career_doc_path("nhl", CURRENT_SEASON, 200)
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = {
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
            def get_skater_summary_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                raise AssertionError("should never be called for an already-fetched player")

            def get_skater_realtime_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                raise AssertionError("should never be called for an already-fetched player")

            def get_goalie_summary_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                raise AssertionError("should never be called for an already-fetched player")

        docs = ensure_career_baselines(
            ExplodingSource(),
            skater_player_ids=[200],
            goalie_player_ids=[],
            current_season=CURRENT_SEASON,
            fetched_at="2026-12-16T00:00:00+00:00",
        )
        assert docs[200]["generated_at"] == "2026-01-01T00:00:00+00:00"

    def test_baseline_as_of_one_season_is_rebuilt_when_season_rolls_over(
        self, tmp_data_dir: Path
    ) -> None:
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

            def get_skater_summary_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                self.calls += 1
                return _fetched(
                    [
                        _skater_summary_row(
                            20252026, games_played=82, toi_per_game=1000.0, points=60, shots=150
                        )
                    ]
                )

            def get_skater_realtime_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                return _fetched(
                    [_skater_realtime_row(20252026, hits=40, blocked_shots=20)],
                    endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
                )

            def get_goalie_summary_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                raise AssertionError("not a goalie")

        source = CountingSource()
        ensure_career_baselines(
            source,
            skater_player_ids=[400],
            goalie_player_ids=[],
            current_season="20262027",
            fetched_at="2026-12-16T00:00:00+00:00",
        )
        assert source.calls == 1
        assert career_doc_path("nhl", "20262027", 400).exists()
        assert "20262027" not in (
            json.loads(career_doc_path("nhl", "20262027", 400).read_text())["prior_seasons_included"]
        )

        docs = ensure_career_baselines(
            source,
            skater_player_ids=[400],
            goalie_player_ids=[],
            current_season="20272028",
            fetched_at="2027-10-08T00:00:00+00:00",
        )
        assert source.calls == 2  # fetched again -- not reused from the old season's file
        assert career_doc_path("nhl", "20272028", 400).exists()
        assert docs[400]["generated_at"] == "2027-10-08T00:00:00+00:00"
        # Last season's snapshot is left alone, not deleted (regenerable,
        # gitignored, never committed -- see career_dir's docstring).
        assert career_doc_path("nhl", "20262027", 400).exists()


class TestEnsureCareerBaselinesFailsClosed:
    """Same "fail closed, keep last good data" property as peers.py (see
    test_peers.py's TestRefreshLeaguePeersFailsClosed and README
    "Nightly automation and deployment"): a career baseline is written
    per-player, inside a loop, and `ensure_career_baselines` validates
    before writing each one -- so if player B's fetch fails after player
    A's already succeeded, player A's file is still a fully valid,
    already-written document (never rolled back or half-written), and
    the exception simply propagates up to whoever called this, which
    (in compute_and_write_player_metrics) happens BEFORE any player doc
    is written at all this run.
    """

    def test_earlier_players_successful_write_survives_a_later_players_failure(
        self, tmp_data_dir: Path
    ) -> None:
        class FailsOnSecondPlayerSource:
            def get_skater_summary_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                if player_id == 501:
                    raise RuntimeError("simulated upstream failure for player 501")
                return _fetched(
                    [
                        _skater_summary_row(
                            20252026, games_played=82, toi_per_game=1000.0, points=60, shots=150
                        )
                    ]
                )

            def get_skater_realtime_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                return _fetched(
                    [_skater_realtime_row(20252026, hits=40, blocked_shots=20)],
                    endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
                )

            def get_goalie_summary_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                raise AssertionError("not a goalie")

        with pytest.raises(RuntimeError, match="simulated upstream failure for player 501"):
            ensure_career_baselines(
                FailsOnSecondPlayerSource(),
                skater_player_ids=[500, 501, 502],
                goalie_player_ids=[],
                current_season=CURRENT_SEASON,
                fetched_at="2026-12-16T00:00:00+00:00",
            )

        # Player 500 was fetched and written before 501 blew up --
        # that file is real, valid data, not something to roll back.
        assert career_doc_path("nhl", CURRENT_SEASON, 500).exists()
        written = json.loads(career_doc_path("nhl", CURRENT_SEASON, 500).read_text())
        assert written["status"] == "ok"
        # 501 (the failure) and 502 (never reached) have no file at all --
        # not a corrupt partial one.
        assert not career_doc_path("nhl", CURRENT_SEASON, 501).exists()
        assert not career_doc_path("nhl", CURRENT_SEASON, 502).exists()


class TestLoadExistingCareerBaselines:
    def test_missing_directory_returns_empty_dict(self, tmp_data_dir: Path) -> None:
        assert load_existing_career_baselines("nhl", as_of_season=CURRENT_SEASON) == {}

    def test_loads_every_written_file_keyed_by_player_id(self, tmp_data_dir: Path) -> None:
        class StubSource:
            def get_skater_summary_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                return _fetched(
                    [
                        _skater_summary_row(
                            20252026, games_played=82, toi_per_game=1000.0, points=60, shots=150
                        )
                    ]
                )

            def get_skater_realtime_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                return _fetched(
                    [_skater_realtime_row(20252026, hits=40, blocked_shots=20)],
                    endpoint="https://api.nhle.com/stats/rest/en/skater/realtime",
                )

            def get_goalie_summary_rows_for_player(self, player_id: int) -> FetchedStatsRows:
                raise AssertionError("not a goalie")

        ensure_career_baselines(
            StubSource(),
            skater_player_ids=[301, 302],
            goalie_player_ids=[],
            current_season=CURRENT_SEASON,
            fetched_at="2026-12-16T00:00:00+00:00",
        )
        loaded = load_existing_career_baselines("nhl", as_of_season=CURRENT_SEASON)
        assert set(loaded) == {301, 302}
