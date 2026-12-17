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
read is -- worth knowing, not disqualifying, and flagged in the README.

A minimum window TOI (`MIN_FORM_WINDOW_TOI_SECONDS`) is required on top
of trend's own game-count/event-count floors for the last10 evaluator --
"on fire"/"ice cold" is a stronger, more attention-grabbing claim than a
plain trend arrow, so it gets an extra, blunter sample-size floor before
it's allowed to fire at all. The season evaluator's analogous floor is
`meets_min_sample` -- the SAME season ranking threshold every other
season stat already has to clear (proposed rather than inventing a
separate number: if a player isn't even season-ranked yet, he shouldn't
get a season form tag either).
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
) -> FormResult:
    """Last-10-vs-season form (scope `SCOPE_LAST10`).

    `stat_status` is the stat's own season `status` (e.g. "ranked") --
    form never fires for a stat that isn't even season-ranked right now.
    `trend_result` is the ALREADY-COMPUTED trend.classify_direction
    result for this same stat/window -- reused rather than recomputed,
    so the two can never silently disagree about whether a real change
    from the player's own season rate happened. `pool` is the same
    season-long position pool used for season percentile ranking.
    """
    if category not in FORM_ELIGIBLE_CATEGORIES:
        return FormResult("not_applicable", None)
    if stat_status != "ranked":
        return FormResult("no_data", None)
    if trend_result.status == "insufficient_games":
        return FormResult("insufficient_games", None)
    if trend_result.status == "insufficient_power":
        return FormResult("insufficient_power", None)
    if trend_result.status != "ok":
        return FormResult("no_data", None)

    if window_toi_seconds < MIN_FORM_WINDOW_TOI_SECONDS:
        return FormResult("insufficient_window_toi", None)

    percentile = _percentile_vs_pool(rolling_value, pool, higher_is_better=higher_is_better)
    if percentile is None:
        return FormResult("no_data", None)

    if percentile >= FORM_HOT_PERCENTILE_THRESHOLD and trend_result.direction == "up":
        return FormResult("ok", TAG_ON_FIRE)
    if percentile <= FORM_COLD_PERCENTILE_THRESHOLD and trend_result.direction == "down":
        return FormResult("ok", TAG_ICE_COLD)
    return FormResult("ok", None)


def classify_season_form(
    *,
    category: str,
    stat_status: str,
    meets_min_sample: bool,
    season_percentile: float | None,
    career_result: CareerResult,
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
    """
    if category not in FORM_ELIGIBLE_CATEGORIES:
        return FormResult("not_applicable", None)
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
