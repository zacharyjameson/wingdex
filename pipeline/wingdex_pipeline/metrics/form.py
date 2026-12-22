"""Form tags: "On fire" / "Ice cold" -- a stronger, narrower claim than
either comparison metrics/trend.py or metrics/career.py already makes.

There are now TWO independent form evaluators, matching the two
independent comparisons every rankable stat already carries:

- `classify_last10_form` (scope `"last10"`): is his last-10 window both
  ranking near the top/bottom of his position AND a noise-cleared
  departure from his OWN SEASON rate? Reuses trend.py's
  `classify_direction` result.
- `classify_season_form` (scope `"season"`): is his SEASON rate both
  ranking near the top/bottom of his position AND a noise-cleared
  departure from his OWN CAREER baseline? Reuses career.py's
  `classify_career_direction` result.

**The two are deliberately independent and may disagree** -- a player
can be having a cold last-10 stretch off a career-best season (season
hot, last10 cold), or a hot last-10 stretch that's still below his own
career norm (season cold/ordinary, last10 hot). Neither evaluator reads
the other's result; each stands on its own comparison (season-vs-career,
last10-vs-season) the same way trend and career already stand on their
own separate comparisons elsewhere in this document.

Both share the same two-part shape: a percentile bar (top/bottom
`FORM_HOT_PERCENTILE_THRESHOLD`/`FORM_COLD_PERCENTILE_THRESHOLD` of the
position pool) AND a noise-cleared directional gap from the relevant
baseline (own season, for last10; own career, for season) -- percentile
alone isn't enough (a player can rank near the top while sitting exactly
where he always does), and a noise-cleared gap alone isn't enough (a
real, sustained move off a low base is still a below-average player, not
"on fire"). See the module docstring history below for the last10
version; the season version is the same idea against a different
baseline.

**Known simplification (last10 only), same one metrics/style.py makes:**
the last-10 rolling value is ranked against the SAME season-long
position pool used for season ranking, because no separate "last-10
league-wide" pool exists in this pipeline's data (no other team's
last-10 window is captured). A player's own noisy 10-game rate is being
ranked as if it were a season rate, which overstates how precise this
read is -- worth knowing, not disqualifying, and flagged in docs/METRICS.md.

A minimum window TOI (`MIN_FORM_WINDOW_TOI_SECONDS`) is required on top
of trend's own game-count/event-count floors for the last10 evaluator --
"on fire"/"ice cold" is a stronger, more attention-grabbing claim than a
plain trend arrow, so it gets an extra, blunter sample-size floor before
it's allowed to fire at all. The season evaluator's analogous floor is
`meets_min_sample` -- the SAME season ranking threshold every other
season stat already has to clear (proposed rather than inventing a
separate number: if a player isn't even season-ranked yet, he shouldn't
get a season form tag either).

**Phase A addition: a second, independent path to last10 "on fire."**
`classify_last10_form` now takes an optional `streak_qualifies` flag
(always False except for points_per_60, the only stat a point streak is
about -- see `metrics/player_metrics.py`, the only caller that ever
passes True) -- True when this player's CURRENT point streak alone has
already cleared this league's `streak_form.on_fire_min_streak_games` bar
(`metrics/streaks.streak_on_fire_qualifies`). "On fire" now fires if
EITHER the pre-existing rate-based test (percentile + trend, unchanged)
OR the streak test passes -- the two are genuinely independent checks on
the same tag, each with its own already-complete gate, so the streak
path can fire even when the rate side has nothing to say (e.g. too few
games/events for the per-60 trend check, or below the per-60 min-sample
TOI floor, while still riding a long real point streak). `basis` on the
returned `FormResult` records which test(s) actually fired ("rate" /
"streak" / "both") so the site can say why. "Ice cold" is explicitly
unchanged -- rate-based only, `basis` is always "rate" when it fires,
and there is no streak-based cold label.

**Precedence when a streak-qualified on_fire and a rate-based ice_cold
would otherwise both be true for the same stat/window (possible in
principle, since the two tests are independent).** `tag` can only ever
hold one value, so a choice has to be made, and on_fire wins: an actual,
ongoing point streak is direct, unambiguous evidence against "ice cold"
(he is, by definition, putting up points right now), so it is not
treated as an equally-valid conflicting signal -- see
`test_form.py::TestClassifyLast10FormStreakBasis::
test_streak_qualified_on_fire_wins_over_a_contradictory_rate_cold_read`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from wingdex_pipeline.metrics.percentiles import percentile_rank
from wingdex_pipeline.metrics.trend import DIRECTION_LABELS, TrendResult

if TYPE_CHECKING:
    from wingdex_pipeline.metrics.career import CareerResult

FORM_HOT_PERCENTILE_THRESHOLD = 80
FORM_COLD_PERCENTILE_THRESHOLD = 20
MIN_FORM_WINDOW_TOI_SECONDS = 6000

# Same categories trend.py/career.py ever assign a direction to -- a stat
# whose category never gets a trend or career comparison (puck_management)
# can't get a form tag either, since both evaluators require a cleared
# direction as half of their own bar.
FORM_ELIGIBLE_CATEGORIES = frozenset(DIRECTION_LABELS)

SCOPE_LAST10 = "last10"
SCOPE_SEASON = "season"

TAG_ON_FIRE = "on_fire"
TAG_ICE_COLD = "ice_cold"

FormStatus = str
# last10 scope: "ok" | "insufficient_games" | "insufficient_power"
#   | "insufficient_window_toi" | "no_data" | "not_applicable"
# season scope: "ok" | "limited_sample" | "no_prior_seasons"
#   | "not_enough_career_data" | "career_baseline_unavailable"
#   | "insufficient_power" | "no_data" | "not_applicable"

# Career-side statuses that mean "there's no usable career baseline to
# compare this season against" -- passed straight through as the season
# form's own status (the honest "says why" the owner asked for), rather
# than collapsed into a generic no_data.
_CAREER_PASSTHROUGH_STATUSES = frozenset(
    {"no_prior_seasons", "not_enough_career_data", "career_baseline_unavailable", "insufficient_power"}
)


@dataclass(frozen=True)
class FormResult:
    """`tag` is only ever non-None when `status == "ok"` -- every other
    status means "this stat/player/window isn't eligible to be judged
    for form at all right now," not "judged and found not hot/cold"
    (that's `status == "ok", tag is None`, a real and common outcome).
    """

    status: FormStatus
    tag: str | None
    # last10 on_fire only (Phase A, point streaks): "rate" | "streak" |
    # "both" | None -- which test(s) produced this tag. Always None for
    # ice_cold and for every season-scope FormResult (classify_season_form
    # never sets this). See module docstring.
    basis: str | None = None


def _percentile_vs_pool(
    value: float | None, pool: list[float], *, higher_is_better: bool
) -> float | None:
    if value is None or not pool:
        return None
    raw = percentile_rank(value, pool)
    return raw if higher_is_better else round(100.0 - raw, 1)


def classify_last10_form(
    *,
    category: str,
    stat_status: str,
    rolling_value: float | None,
    pool: list[float],
    higher_is_better: bool,
    trend_result: TrendResult,
    window_toi_seconds: int,
    streak_qualifies: bool = False,
    rate_form_supported: bool = True,
) -> FormResult:
    """Last-10-vs-season form (scope `SCOPE_LAST10`).

    `stat_status` is the stat's own season `status` (e.g. "ranked") --
    the rate-based test never fires for a stat that isn't even
    season-ranked right now. `trend_result` is the ALREADY-COMPUTED
    trend.classify_direction result for this same stat/window -- reused
    rather than recomputed, so the two can never silently disagree about
    whether a real change from the player's own season rate happened.
    `pool` is the same season-long position pool used for season
    percentile ranking. `streak_qualifies` is the Phase A streak test's
    own, already-decided pass/fail (see module docstring) -- independent
    of every gate above, so it's checked and can return on_fire on its
    own even when the rate side's gates aren't cleared.

    `rate_form_supported` (Phase B, default True): False for a league
    whose `capabilities.rate_form` is False -- no current league
    (Phase C added real per-game skater TOI, and with it rate_form, for
    PWHL too) -- the rate-based test (percentile + trend-noise-cleared
    gap) is never evaluated at all in that case, not even attempted and
    found wanting, since it isn't a meaningful comparison for this
    league in the first place (see config/leagues.json's per-league
    capabilities). The streak path is UNAFFECTED by this flag -- it's
    the one form
    mechanism that works for every league, see module docstring. When
    False and the streak test also doesn't qualify, status is
    `"not_available_for_league"`, an honest "this isn't a thing here
    yet," never one of the rate test's own insufficient_* statuses
    (which would wrongly imply more data could someday fix it).
    """
    if category not in FORM_ELIGIBLE_CATEGORIES:
        return FormResult("not_applicable", None, None)

    if not rate_form_supported:
        if streak_qualifies:
            return FormResult("ok", TAG_ON_FIRE, "streak")
        return FormResult("not_available_for_league", None, None)

    # The rate-based test's own gates, in EXACTLY the same order/
    # precedence this function has always used -- computed into a status
    # string (not an early return) so the streak path below still gets a
    # chance to fire regardless of what these say, but the specific
    # "why not" status is preserved for the fallback at the bottom when
    # neither test ends up firing.
    percentile: float | None = None
    if stat_status != "ranked":
        rate_status = "no_data"
    elif trend_result.status == "insufficient_games":
        rate_status = "insufficient_games"
    elif trend_result.status == "insufficient_power":
        rate_status = "insufficient_power"
    elif trend_result.status != "ok":
        rate_status = "no_data"
    elif window_toi_seconds < MIN_FORM_WINDOW_TOI_SECONDS:
        rate_status = "insufficient_window_toi"
    else:
        percentile = _percentile_vs_pool(rolling_value, pool, higher_is_better=higher_is_better)
        rate_status = "no_data" if percentile is None else "ok"

    rate_hot = False
    rate_cold = False
    if rate_status == "ok":
        rate_hot = percentile >= FORM_HOT_PERCENTILE_THRESHOLD and trend_result.direction == "up"
        rate_cold = percentile <= FORM_COLD_PERCENTILE_THRESHOLD and trend_result.direction == "down"

    if rate_hot and streak_qualifies:
        return FormResult("ok", TAG_ON_FIRE, "both")
    if rate_hot:
        return FormResult("ok", TAG_ON_FIRE, "rate")
    if streak_qualifies:
        return FormResult("ok", TAG_ON_FIRE, "streak")
    if rate_cold:
        return FormResult("ok", TAG_ICE_COLD, "rate")

    if rate_status == "ok":
        return FormResult("ok", None, None)
    return FormResult(rate_status, None, None)


def classify_season_form(
    *,
    category: str,
    stat_status: str,
    meets_min_sample: bool,
    season_percentile: float | None,
    career_result: CareerResult | None,
    career_supported: bool = True,
) -> FormResult:
    """Season-vs-career form (scope `SCOPE_SEASON`).

    `season_percentile` is the stat's own already-computed season
    percentile (already flipped for a lower-is-better stat, same number
    stored in the stat document's `percentile` field) -- reused rather
    than recomputed. `career_result` is the ALREADY-COMPUTED
    career.classify_career_direction result for this same stat -- reused
    rather than recomputed, so the two can never silently disagree about
    whether this season is a real, noise-cleared departure from this
    player's own career norm.

    `meets_min_sample` is the player's existing season min-sample gate
    (the same `skater_toi_seconds`/`goalie_shots_against` threshold
    every other season stat already has to clear) -- proposed as the
    season form's own sample floor rather than inventing a new number.

    `career_supported` (Phase B, default True): False for a league whose
    `capabilities.career` is False (still PWHL, as of Phase C -- real
    per-game skater TOI unlocked rate_form/style, but no career-history
    endpoint is wired up yet) -- there is no career baseline at all for
    that league this version (see metrics/career.py and
    config/leagues.json's per-league capabilities), so `career_result`
    is never computed/passed (None) and this function returns an
    honest `"not_available_for_league"` status instead of ever touching
    `career_result`.
    """
    if category not in FORM_ELIGIBLE_CATEGORIES:
        return FormResult("not_applicable", None)
    if not career_supported:
        return FormResult("not_available_for_league", None)
    assert career_result is not None  # guaranteed when career_supported=True
    if stat_status != "ranked" or not meets_min_sample:
        return FormResult("limited_sample", None)

    if career_result.status in _CAREER_PASSTHROUGH_STATUSES:
        return FormResult(career_result.status, None)
    if career_result.status != "ok":
        return FormResult("no_data", None)

    if season_percentile is None:
        return FormResult("no_data", None)

    if season_percentile >= FORM_HOT_PERCENTILE_THRESHOLD and career_result.direction == "up":
        return FormResult("ok", TAG_ON_FIRE)
    if season_percentile <= FORM_COLD_PERCENTILE_THRESHOLD and career_result.direction == "down":
        return FormResult("ok", TAG_ICE_COLD)
    return FormResult("ok", None)
