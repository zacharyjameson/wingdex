from __future__ import annotations

from wingdex_pipeline.metrics.career import CareerResult
from wingdex_pipeline.metrics.form import (
    FORM_COLD_PERCENTILE_THRESHOLD,
    FORM_HOT_PERCENTILE_THRESHOLD,
    MIN_FORM_WINDOW_TOI_SECONDS,
    TAG_ICE_COLD,
    TAG_ON_FIRE,
    classify_last10_form,
    classify_season_form,
)
from wingdex_pipeline.metrics.trend import TrendResult

POOL = [float(v) for v in range(1, 101)]  # 1..100, so percentile_rank(v, POOL) == v - 0.5 for v in POOL
AMPLE_TOI = MIN_FORM_WINDOW_TOI_SECONDS + 1000

_OK_UP = TrendResult("ok", "up", "trending up")
_OK_DOWN = TrendResult("ok", "down", "trending down")
_OK_NO_CHANGE = TrendResult("ok", "no_clear_change", "no clear change")
_INSUFFICIENT_GAMES = TrendResult("insufficient_games", None, "not enough games yet")
_INSUFFICIENT_POWER = TrendResult("insufficient_power", None, "too few events to call a trend")
_NOT_APPLICABLE_TREND = TrendResult("not_applicable", None, None)
_NO_DATA_TREND = TrendResult("no_data", None, None)

_OK_UP_CAREER = CareerResult("ok", "up", "above his career norm")
_OK_DOWN_CAREER = CareerResult("ok", "down", "below his career norm")
_OK_NO_CHANGE_CAREER = CareerResult("ok", "no_clear_change", "in line with his career norm")
_NO_PRIOR_SEASONS_CAREER = CareerResult("no_prior_seasons", None, "no prior NHL seasons")
_NOT_ENOUGH_CAREER_DATA = CareerResult("not_enough_career_data", None, "not enough career data yet")
_CAREER_UNAVAILABLE = CareerResult(
    "career_baseline_unavailable", None, "career data temporarily unavailable"
)
_CAREER_INSUFFICIENT_POWER = CareerResult(
    "insufficient_power", None, "too few events to compare to his career", "season_thin"
)
_NOT_APPLICABLE_CAREER = CareerResult("not_applicable", None, None)
_NO_DATA_CAREER = CareerResult("no_data", None, None)


def _last10(**overrides):
    kwargs = {
        "category": "production",
        "stat_status": "ranked",
        "rolling_value": 90.0,
        "pool": POOL,
        "higher_is_better": True,
        "trend_result": _OK_UP,
        "window_toi_seconds": AMPLE_TOI,
    }
    kwargs.update(overrides)
    return classify_last10_form(**kwargs)


def _season(**overrides):
    kwargs = {
        "category": "production",
        "stat_status": "ranked",
        "meets_min_sample": True,
        "season_percentile": 90.0,
        "career_result": _OK_UP_CAREER,
    }
    kwargs.update(overrides)
    return classify_season_form(**kwargs)


class TestClassifyLast10FormGating:
    def test_puck_management_category_is_not_applicable(self) -> None:
        result = _last10(category="puck_management", trend_result=_NOT_APPLICABLE_TREND)
        assert result.status == "not_applicable"
        assert result.tag is None

    def test_unranked_stat_status_is_no_data(self) -> None:
        result = _last10(stat_status="limited_sample")
        assert result.status == "no_data"
        assert result.tag is None

    def test_insufficient_games_mirrors_trend_status(self) -> None:
        result = _last10(trend_result=_INSUFFICIENT_GAMES)
        assert result.status == "insufficient_games"
        assert result.tag is None

    def test_insufficient_power_mirrors_trend_status(self) -> None:
        result = _last10(trend_result=_INSUFFICIENT_POWER)
        assert result.status == "insufficient_power"
        assert result.tag is None

    def test_trend_no_data_propagates_as_no_data(self) -> None:
        result = _last10(trend_result=_NO_DATA_TREND)
        assert result.status == "no_data"
        assert result.tag is None

    def test_below_minimum_window_toi_is_insufficient_window_toi(self) -> None:
        result = _last10(window_toi_seconds=MIN_FORM_WINDOW_TOI_SECONDS - 1)
        assert result.status == "insufficient_window_toi"
        assert result.tag is None

    def test_exactly_at_minimum_window_toi_is_evaluated(self) -> None:
        result = _last10(window_toi_seconds=MIN_FORM_WINDOW_TOI_SECONDS)
        assert result.status == "ok"

    def test_missing_rolling_value_is_no_data(self) -> None:
        result = _last10(rolling_value=None)
        assert result.status == "no_data"

    def test_empty_pool_is_no_data(self) -> None:
        result = _last10(pool=[])
        assert result.status == "no_data"


class TestClassifyLast10FormTagging:
    def test_high_percentile_and_trend_up_is_on_fire(self) -> None:
        result = _last10(rolling_value=95.0, trend_result=_OK_UP)
        assert result.status == "ok"
        assert result.tag == TAG_ON_FIRE

    def test_low_percentile_and_trend_down_is_ice_cold(self) -> None:
        result = _last10(rolling_value=5.0, trend_result=_OK_DOWN)
        assert result.status == "ok"
        assert result.tag == TAG_ICE_COLD

    def test_high_percentile_without_trend_up_gets_no_tag(self) -> None:
        result = _last10(rolling_value=95.0, trend_result=_OK_NO_CHANGE)
        assert result.status == "ok"
        assert result.tag is None

    def test_trend_up_without_high_percentile_gets_no_tag(self) -> None:
        result = _last10(rolling_value=50.0, trend_result=_OK_UP)
        assert result.status == "ok"
        assert result.tag is None

    def test_trend_down_with_high_percentile_gets_no_tag(self) -> None:
        result = _last10(rolling_value=95.0, trend_result=_OK_DOWN)
        assert result.status == "ok"
        assert result.tag is None

    def test_on_fire_basis_is_rate_when_only_the_rate_test_fires(self) -> None:
        result = _last10(rolling_value=95.0, trend_result=_OK_UP)
        assert result.tag == TAG_ON_FIRE
        assert result.basis == "rate"

    def test_ice_cold_basis_is_always_rate_when_streak_does_not_qualify(self) -> None:
        result = _last10(rolling_value=5.0, trend_result=_OK_DOWN)
        assert result.tag == TAG_ICE_COLD
        assert result.basis == "rate"

    def test_no_tag_has_no_basis(self) -> None:
        result = _last10(rolling_value=50.0, trend_result=_OK_NO_CHANGE)
        assert result.tag is None
        assert result.basis is None


class TestClassifyLast10FormStreakBasis:
    """Phase A, point streaks: a second, independent path to "on fire,"
    via `streak_qualifies` -- see metrics/streaks.py's
    streak_on_fire_qualifies and metrics/form.py's module docstring.
    """

    def test_streak_alone_qualifies_on_fire_with_basis_streak(self) -> None:
        # Rate side clearly NOT hot (trend no_clear_change) -- only the
        # streak test fires.
        result = _last10(rolling_value=50.0, trend_result=_OK_NO_CHANGE, streak_qualifies=True)
        assert result.status == "ok"
        assert result.tag == TAG_ON_FIRE
        assert result.basis == "streak"

    def test_rate_and_streak_both_qualify_basis_is_both(self) -> None:
        result = _last10(rolling_value=95.0, trend_result=_OK_UP, streak_qualifies=True)
        assert result.tag == TAG_ON_FIRE
        assert result.basis == "both"

    def test_streak_qualifies_overrides_an_insufficient_games_rate_status(self) -> None:
        # The streak path doesn't need ANY of the rate test's own gates
        # cleared -- a long real point streak can still be "on fire" even
        # when the rolling-window trend itself can't be evaluated at all
        # (e.g. too few games with this team yet).
        result = _last10(trend_result=_INSUFFICIENT_GAMES, streak_qualifies=True)
        assert result.status == "ok"
        assert result.tag == TAG_ON_FIRE
        assert result.basis == "streak"

    def test_streak_qualifies_overrides_insufficient_power(self) -> None:
        result = _last10(trend_result=_INSUFFICIENT_POWER, streak_qualifies=True)
        assert result.status == "ok"
        assert result.tag == TAG_ON_FIRE
        assert result.basis == "streak"

    def test_streak_qualifies_overrides_unranked_stat_status(self) -> None:
        result = _last10(stat_status="limited_sample", streak_qualifies=True)
        assert result.status == "ok"
        assert result.tag == TAG_ON_FIRE
        assert result.basis == "streak"

    def test_streak_qualifies_overrides_insufficient_window_toi(self) -> None:
        result = _last10(
            window_toi_seconds=MIN_FORM_WINDOW_TOI_SECONDS - 1, streak_qualifies=True
        )
        assert result.status == "ok"
        assert result.tag == TAG_ON_FIRE
        assert result.basis == "streak"

    def test_streak_does_not_qualify_by_default(self) -> None:
        # Sanity check: streak_qualifies defaults to False, so an
        # otherwise-unremarkable rate read stays untagged.
        result = _last10(rolling_value=50.0, trend_result=_OK_NO_CHANGE)
        assert result.tag is None

    def test_streak_qualified_on_fire_wins_over_a_contradictory_rate_cold_read(self) -> None:
        # There is no streak-based cold label, and a streak-qualified
        # on_fire takes precedence over a simultaneous rate-based cold
        # read -- a real, ongoing point streak directly contradicts "ice
        # cold" (he is, by definition, not cold right now), so the two
        # are not treated as equally valid and conflicting: on_fire wins.
        result = _last10(rolling_value=5.0, trend_result=_OK_DOWN, streak_qualifies=True)
        assert result.tag == TAG_ON_FIRE
        assert result.basis == "streak"

    def test_hot_threshold_is_inclusive(self) -> None:
        assert FORM_HOT_PERCENTILE_THRESHOLD == 80
        # 80.5 is not in POOL: count_less=80, count_equal=0 -> pct == 80.0
        result = _last10(rolling_value=80.5, trend_result=_OK_UP)
        assert result.tag == TAG_ON_FIRE

    def test_cold_threshold_is_inclusive(self) -> None:
        assert FORM_COLD_PERCENTILE_THRESHOLD == 20
        result = _last10(rolling_value=20.5, trend_result=_OK_DOWN)
        assert result.tag == TAG_ICE_COLD

    def test_lower_is_better_stat_flips_percentile_before_judging(self) -> None:
        result = _last10(rolling_value=5.0, higher_is_better=False, trend_result=_OK_UP)
        assert result.tag == TAG_ON_FIRE
        cold_result = _last10(rolling_value=95.0, higher_is_better=False, trend_result=_OK_DOWN)
        assert cold_result.tag == TAG_ICE_COLD


class TestClassifySeasonFormGating:
    def test_puck_management_category_is_not_applicable(self) -> None:
        result = _season(category="puck_management", career_result=_NOT_APPLICABLE_CAREER)
        assert result.status == "not_applicable"
        assert result.tag is None

    def test_unranked_stat_status_is_limited_sample(self) -> None:
        result = _season(stat_status="limited_sample")
        assert result.status == "limited_sample"
        assert result.tag is None

    def test_not_meeting_min_sample_is_limited_sample(self) -> None:
        result = _season(meets_min_sample=False)
        assert result.status == "limited_sample"
        assert result.tag is None

    def test_no_prior_seasons_passes_through(self) -> None:
        result = _season(career_result=_NO_PRIOR_SEASONS_CAREER)
        assert result.status == "no_prior_seasons"
        assert result.tag is None

    def test_not_enough_career_data_passes_through(self) -> None:
        result = _season(career_result=_NOT_ENOUGH_CAREER_DATA)
        assert result.status == "not_enough_career_data"
        assert result.tag is None

    def test_career_baseline_unavailable_passes_through(self) -> None:
        # The real "no usable career baseline this run" case -- an
        # honest, run-level status, not a fact about the player.
        result = _season(career_result=_CAREER_UNAVAILABLE)
        assert result.status == "career_baseline_unavailable"
        assert result.tag is None

    def test_career_insufficient_power_passes_through(self) -> None:
        result = _season(career_result=_CAREER_INSUFFICIENT_POWER)
        assert result.status == "insufficient_power"
        assert result.tag is None

    def test_career_no_data_is_no_data(self) -> None:
        result = _season(career_result=_NO_DATA_CAREER)
        assert result.status == "no_data"
        assert result.tag is None

    def test_missing_season_percentile_is_no_data(self) -> None:
        result = _season(season_percentile=None)
        assert result.status == "no_data"


class TestClassifySeasonFormTagging:
    def test_high_percentile_and_career_up_is_on_fire(self) -> None:
        result = _season(season_percentile=95.0, career_result=_OK_UP_CAREER)
        assert result.status == "ok"
        assert result.tag == TAG_ON_FIRE

    def test_low_percentile_and_career_down_is_ice_cold(self) -> None:
        result = _season(season_percentile=5.0, career_result=_OK_DOWN_CAREER)
        assert result.status == "ok"
        assert result.tag == TAG_ICE_COLD

    def test_star_player_at_top_percentile_with_no_career_change_gets_no_tag(self) -> None:
        # The explicit case the owner asked for: a star sitting at the
        # top of the league, but exactly in line with his OWN career
        # norm, must NOT get a season form tag -- percentile alone is
        # not enough without a real, noise-cleared departure from his
        # own history.
        result = _season(season_percentile=99.0, career_result=_OK_NO_CHANGE_CAREER)
        assert result.status == "ok"
        assert result.tag is None

    def test_high_percentile_without_career_up_gets_no_tag(self) -> None:
        result = _season(season_percentile=95.0, career_result=_OK_DOWN_CAREER)
        assert result.tag is None


class TestFormEvaluatorsAreIndependent:
    """The owner's explicit ask: last10 and season form must be
    computable independently and may disagree."""

    def test_season_hot_and_last10_cold_can_coexist(self) -> None:
        season_result = _season(season_percentile=95.0, career_result=_OK_UP_CAREER)
        last10_result = _last10(rolling_value=5.0, trend_result=_OK_DOWN)
        assert season_result.tag == TAG_ON_FIRE
        assert last10_result.tag == TAG_ICE_COLD

    def test_season_cold_and_last10_hot_can_coexist(self) -> None:
        season_result = _season(season_percentile=5.0, career_result=_OK_DOWN_CAREER)
        last10_result = _last10(rolling_value=95.0, trend_result=_OK_UP)
        assert season_result.tag == TAG_ICE_COLD
        assert last10_result.tag == TAG_ON_FIRE
