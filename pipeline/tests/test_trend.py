from __future__ import annotations

from wingdex_pipeline.metrics.rates import GOALIE_RATE_SPECS, SKATER_RATE_SPECS
from wingdex_pipeline.metrics.trend import (
    BINOMIAL_MIN_TRIALS_FOR_TREND_POWER,
    MIN_ROLLING_GAMES_FOR_TREND,
    NOT_ENOUGH_GAMES_LABEL,
    POISSON_MIN_EVENTS_FOR_TREND_POWER,
    TOO_FEW_EVENTS_LABEL,
    NoiseEstimate,
    binomial_rate_se,
    classify_direction,
    poisson_rate_se,
    rolling_window_noise_estimate,
)


class TestPoissonRateSe:
    def test_known_count_gives_sqrt_count_plus_half_over_exposure(self) -> None:
        # events=8, exposure=2 hours, scale=1 -> sqrt(8.5)/2 = 1.4577...
        se = poisson_rate_se(8, 2.0, scale=1.0)
        assert se is not None
        assert round(se, 4) == round((8.5**0.5) / 2.0, 4)

    def test_zero_events_does_not_collapse_to_zero(self) -> None:
        # The continuity correction means even a flat zero still has a
        # nonzero (and thus usable) noise estimate.
        se = poisson_rate_se(0, 1.0, scale=1.0)
        assert se is not None
        assert se > 0.0
        assert round(se, 4) == round(0.5**0.5, 4)

    def test_tiny_count_is_still_well_defined(self) -> None:
        se = poisson_rate_se(1, 0.5, scale=3600.0)
        assert se is not None
        assert se > 0.0

    def test_zero_exposure_returns_none(self) -> None:
        assert poisson_rate_se(5, 0.0, scale=1.0) is None

    def test_negative_exposure_returns_none(self) -> None:
        # Shouldn't happen in practice, but a negative denominator must
        # not produce a nonsensical (e.g. negative or complex) result.
        assert poisson_rate_se(5, -1.0, scale=1.0) is None

    def test_larger_count_gives_smaller_relative_noise(self) -> None:
        # More events over proportionally more exposure -> same rate,
        # smaller relative (and here, absolute) standard error -- a
        # bigger sample should look more trustworthy, not less.
        se_small = poisson_rate_se(2, 1.0, scale=1.0)
        se_big = poisson_rate_se(20, 10.0, scale=1.0)
        assert se_small is not None and se_big is not None
        assert se_big < se_small


class TestBinomialRateSe:
    def test_known_proportion_matches_agresti_coull_formula(self) -> None:
        # successes=9, trials=10 -> p~=(9+2)/(10+4)=11/14, n~=14
        se = binomial_rate_se(9, 10)
        p_tilde = 11 / 14
        expected = (p_tilde * (1 - p_tilde) / 14) ** 0.5
        assert round(se, 6) == round(expected, 6)

    def test_perfect_record_does_not_collapse_to_zero(self) -> None:
        # All saves, no goals against (p=1.0 raw) -- without the
        # Agresti-Coull adjustment this would be a zero-width estimate,
        # flagging any nonzero gap at all as a "trend."
        se = binomial_rate_se(10, 10)
        assert se > 0.0

    def test_zero_record_does_not_collapse_to_zero(self) -> None:
        se = binomial_rate_se(0, 10)
        assert se > 0.0

    def test_zero_trials_still_returns_a_wide_estimate(self) -> None:
        # No shots faced at all in the window -- the pseudo-counts keep
        # the adjusted denominator positive, so this is still a (wide,
        # honest) number rather than undefined.
        se = binomial_rate_se(0, 0)
        assert se > 0.0

    def test_more_trials_gives_smaller_noise_at_same_rate(self) -> None:
        se_small = binomial_rate_se(9, 10)
        se_big = binomial_rate_se(90, 100)
        assert se_big < se_small


class TestRollingWindowNoiseEstimate:
    def test_poisson_spec_uses_numerator_and_denominator_sums(self) -> None:
        spec = SKATER_RATE_SPECS["points_per_60"]
        games = [{"points": 2, "toi_seconds": 1200}, {"points": 1, "toi_seconds": 1200}]
        noise = rolling_window_noise_estimate(games, spec)
        # events=3 (summed points), exposure=2400 (summed toi_seconds,
        # left in seconds -- the SECONDS_PER_HOUR scale below is what
        # converts it, same as ratio_of_sums does for the rate itself).
        expected_se = poisson_rate_se(3, 2400, scale=3600.0)
        assert noise.se == expected_se
        # 3 events < POISSON_MIN_EVENTS_FOR_TREND_POWER (6) -> no power.
        assert noise.has_power is False

    def test_poisson_spec_has_power_once_event_count_clears_floor(self) -> None:
        spec = SKATER_RATE_SPECS["points_per_60"]
        games = [{"points": POISSON_MIN_EVENTS_FOR_TREND_POWER, "toi_seconds": 9000}]
        noise = rolling_window_noise_estimate(games, spec)
        assert noise.has_power is True

    def test_binomial_spec_uses_saves_and_shots_against(self) -> None:
        spec = GOALIE_RATE_SPECS["save_pct"]
        games = [{"saves": 9, "shots_against": 10}]
        noise = rolling_window_noise_estimate(games, spec)
        expected_se = binomial_rate_se(9, 10)
        assert noise.se == expected_se
        # 10 trials << BINOMIAL_MIN_TRIALS_FOR_TREND_POWER (60).
        assert noise.has_power is False

    def test_binomial_spec_has_power_once_trial_count_clears_floor(self) -> None:
        spec = GOALIE_RATE_SPECS["save_pct"]
        games = [
            {
                "saves": BINOMIAL_MIN_TRIALS_FOR_TREND_POWER - 2,
                "shots_against": BINOMIAL_MIN_TRIALS_FOR_TREND_POWER,
            }
        ]
        noise = rolling_window_noise_estimate(games, spec)
        assert noise.has_power is True

    def test_empty_games_returns_none_se_for_poisson_spec(self) -> None:
        spec = SKATER_RATE_SPECS["points_per_60"]
        noise = rolling_window_noise_estimate([], spec)
        assert noise.se is None
        assert noise.has_power is False

    def test_empty_games_returns_a_wide_estimate_for_binomial_spec(self) -> None:
        # No games -> zero trials, but the Agresti-Coull pseudo-counts
        # still make this well-defined (see TestBinomialRateSe above).
        spec = GOALIE_RATE_SPECS["save_pct"]
        noise = rolling_window_noise_estimate([], spec)
        assert noise.se is not None
        assert noise.se > 0.0
        assert noise.has_power is False


class TestClassifyDirection:
    # A noise estimate with ample power, reused across tests that are
    # exercising the direction math rather than the power gate itself.
    _POWERED = NoiseEstimate(se=1.0, has_power=True)

    def test_large_gap_up_is_trending_up_for_production(self) -> None:
        result = classify_direction(
            10.0, 1.0, noise=self._POWERED, category="production", rolling_games_count=10
        )
        assert result.status == "ok"
        assert result.direction == "up"
        assert result.direction_label == "trending up"

    def test_large_gap_down_is_trending_down_for_production(self) -> None:
        result = classify_direction(
            1.0, 10.0, noise=self._POWERED, category="production", rolling_games_count=10
        )
        assert result.status == "ok"
        assert result.direction == "down"
        assert result.direction_label == "trending down"

    def test_small_gap_within_noise_threshold_is_no_clear_change(self) -> None:
        # noise.se=1.0, threshold = 2.0 * 1.0 = 2.0; gap of 0.2 is well inside.
        result = classify_direction(
            5.0, 5.2, noise=self._POWERED, category="production", rolling_games_count=10
        )
        assert result.status == "ok"
        assert result.direction == "no_clear_change"
        assert result.direction_label == "no clear change"

    def test_gap_exactly_at_threshold_is_no_clear_change_not_up(self) -> None:
        # Strictly-greater-than semantics: a gap exactly equal to the
        # threshold (2.0 * se) must not count as clearing it.
        result = classify_direction(
            3.0, 1.0, noise=self._POWERED, category="production", rolling_games_count=10
        )
        assert result.direction == "no_clear_change"

    def test_activity_category_uses_more_less_active_wording(self) -> None:
        up = classify_direction(10.0, 1.0, noise=self._POWERED, category="activity", rolling_games_count=10)
        down = classify_direction(1.0, 10.0, noise=self._POWERED, category="activity", rolling_games_count=10)
        assert (up.direction, up.direction_label) == ("up", "more active")
        assert (down.direction, down.direction_label) == ("down", "less active")

    def test_goaltending_category_uses_trending_wording(self) -> None:
        result = classify_direction(
            10.0, 1.0, noise=self._POWERED, category="goaltending", rolling_games_count=10
        )
        assert (result.direction, result.direction_label) == ("up", "trending up")

    def test_puck_management_never_gets_a_direction_label(self) -> None:
        # Giveaway/takeaway differential: never framed as a trend at all,
        # even with a huge, obvious gap and plenty of games -- avoids
        # implying a judgment about a scorer-dependent stat.
        result = classify_direction(
            100.0, -100.0, noise=self._POWERED, category="puck_management", rolling_games_count=10
        )
        assert result.status == "not_applicable"
        assert result.direction is None
        assert result.direction_label is None

    def test_fewer_than_min_games_gives_not_enough_games_status(self) -> None:
        # Even a huge, obvious gap must not be labeled "up"/"down"/
        # "no clear change" when the rolling window itself is short.
        result = classify_direction(
            100.0,
            1.0,
            noise=NoiseEstimate(se=0.1, has_power=True),
            category="production",
            rolling_games_count=3,
        )
        assert result.status == "insufficient_games"
        assert result.direction is None
        assert result.direction_label == NOT_ENOUGH_GAMES_LABEL

    def test_min_games_boundary(self) -> None:
        below = classify_direction(
            5.0,
            5.0,
            noise=self._POWERED,
            category="production",
            rolling_games_count=MIN_ROLLING_GAMES_FOR_TREND - 1,
        )
        at = classify_direction(
            5.0,
            5.0,
            noise=self._POWERED,
            category="production",
            rolling_games_count=MIN_ROLLING_GAMES_FOR_TREND,
        )
        assert below.status == "insufficient_games"
        assert at.status == "ok"

    def test_missing_rolling_value_gives_no_data_status(self) -> None:
        result = classify_direction(
            None, 5.0, noise=self._POWERED, category="production", rolling_games_count=10
        )
        assert result.status == "no_data"
        assert result.direction is None

    def test_missing_season_value_gives_no_data_status(self) -> None:
        result = classify_direction(
            5.0, None, noise=self._POWERED, category="production", rolling_games_count=10
        )
        assert result.status == "no_data"
        assert result.direction is None

    def test_no_noise_gives_no_data_status(self) -> None:
        result = classify_direction(
            100.0, 1.0, noise=None, category="production", rolling_games_count=10
        )
        assert result.status == "no_data"
        assert result.direction is None

    def test_noise_with_none_se_gives_no_data_status(self) -> None:
        result = classify_direction(
            100.0,
            1.0,
            noise=NoiseEstimate(se=None, has_power=True),
            category="production",
            rolling_games_count=10,
        )
        assert result.status == "no_data"
        assert result.direction is None

    def test_zero_se_gives_no_data_status(self) -> None:
        # Degenerate case: a zero-width noise estimate (shouldn't happen
        # given the continuity corrections, but must not be allowed to
        # make ANY nonzero gap "up" or "down" if it ever does).
        result = classify_direction(
            5.0,
            4.0,
            noise=NoiseEstimate(se=0.0, has_power=True),
            category="production",
            rolling_games_count=10,
        )
        assert result.status == "no_data"
        assert result.direction is None

    def test_insufficient_games_takes_priority_over_missing_data(self) -> None:
        # Both conditions hold at once (short window AND no noise) --
        # the "not enough games yet" status should win, since that's the
        # more informative/actionable explanation for the site to show.
        result = classify_direction(
            None, None, noise=None, category="production", rolling_games_count=2
        )
        assert result.status == "insufficient_games"
        assert result.direction_label == NOT_ENOUGH_GAMES_LABEL

    def test_no_power_gives_too_few_events_status(self) -> None:
        # Enough games, enough data to compute a noise estimate, but the
        # underlying event/trial count is too small for the test to have
        # any real power -- this must win over computing a (meaningless)
        # direction, and must NOT be reported as "no clear change".
        result = classify_direction(
            2.0,
            0.0,
            noise=NoiseEstimate(se=1.0, has_power=False),
            category="production",
            rolling_games_count=10,
        )
        assert result.status == "insufficient_power"
        assert result.direction is None
        assert result.direction_label == TOO_FEW_EVENTS_LABEL

    def test_no_power_wins_over_what_would_otherwise_be_a_real_direction(self) -> None:
        # Even a gap that WOULD clear the noise threshold must not be
        # reported as a direction if the underlying count was too small
        # to trust the noise estimate itself.
        result = classify_direction(
            100.0,
            1.0,
            noise=NoiseEstimate(se=1.0, has_power=False),
            category="production",
            rolling_games_count=10,
        )
        assert result.status == "insufficient_power"
        assert result.direction is None

    def test_insufficient_games_takes_priority_over_no_power(self) -> None:
        result = classify_direction(
            None,
            None,
            noise=NoiseEstimate(se=None, has_power=False),
            category="production",
            rolling_games_count=2,
        )
        assert result.status == "insufficient_games"
