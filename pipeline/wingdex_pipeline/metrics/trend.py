"""Rolling-vs-season trend direction, and the stat-category-specific
wording used for it.

A rolling window is a small sample (up to 10 games), so it will always
bounce around more than a full-season number just from ordinary
game-to-game noise -- that's not a real change in how someone's playing,
it's the same reason a coin can land heads 7 times in 10 flips without
the coin being unfair. To avoid reporting every such wiggle as "trending
up" or "trending down," we only assign a direction when the gap between
the rolling value and the season-with-this-team baseline clearly exceeds
how much THIS player's own rolling-window estimate should wobble by
chance alone.

**Why "within-player," not "between-player."** An earlier version of
this module sized the noise threshold off of half a standard deviation
of the stat across the league's qualifying peer pool -- i.e., how much
players typically differ *from each other* this season. That's the
wrong ruler for this job: it answers "is this player unusual compared to
the league," not "did this player's own number move more than a small
sample of his own games would wobble by chance." This module instead
estimates the rolling window's *own* sampling noise directly from its
underlying event counts and ice time:

- **Counting stats (points, shots, hits+blocks, goals against) are
  modeled as Poisson.** A Poisson process is the standard model for
  "how many times did a somewhat-rare, roughly-independent event happen
  in a fixed span" -- goals, shots, hits are a reasonable fit. A
  Poisson count's own variance is just the count itself (its defining
  property), so the standard error of a rate built from `count /
  exposure` is `sqrt(count) / exposure`. A flat zero events across a
  rolling window doesn't mean the *true* underlying rate is exactly
  zero, it just means we don't have enough looks to tell -- so rather
  than let a zero count collapse the noise threshold to a meaningless
  zero width, we add a standard continuity correction
  (`POISSON_CONTINUITY_CORRECTION = 0.5`) before taking the square
  root. This is a well-known, conservative patch to small-count Poisson
  estimates, not a novel invention for this project.
- **Save percentage is modeled as binomial**, not Poisson -- it's a
  hit-or-miss rate (a shot is either saved or it isn't), not a count of
  rare events. The standard error of a binomial proportion is
  `sqrt(p*(1-p)/n)`. We use the standard Agresti-Coull ("add two
  successes and two misses") adjustment
  (`AGRESTI_COULL_PSEUDO_SUCCESSES = 2`) so a shutout stretch (p=1) or a
  leaky one (p=0) doesn't collapse the estimate to zero width either.
- **We only model the rolling window's own noise, not the season
  baseline's.** The season-with-this-team value is built from
  (almost always) more games than the 10-game rolling window, so its
  own sampling error is smaller and, as a deliberate simplification,
  treated as negligible next to the rolling window's.

**The threshold multiplier, and what it actually measures.** A
direction is only assigned when the rolling-vs-season gap clears
`NOISE_THRESHOLD_SE_MULTIPLIER` standard errors of the rolling window's
own noise. An earlier revision of this module set this to 1.5 based on
a *season-long flip-rate simulation*: for a stable player, re-evaluating
the label after every game across a season, the label changed only
~3.7% of the time at 1.5x (vs. ~29.4% for the old between-player
threshold it replaced). That simulation is a real, useful number, but it
measures something gentler than it sounds -- consecutive 10-game windows
share 9 of their 10 games, so they're highly correlated and rarely cross
a threshold boundary from one night to the next *regardless* of how
loose the threshold is. It answers "how often does this label flicker
night to night," not "how often would a single trend check, looked at
in isolation, be wrong."

That second question -- the single-check false-positive rate -- is what
actually matters for trusting a label the first time you see it, and
it's a very different number: at 1.5x, a single check on a stable
player at a realistic event count false-positives roughly 13-17% of the
time (verified by direct Monte Carlo simulation over a range of event
counts, not inferred from the season-flip number). That's because 1.5
standard errors is a fairly loose two-tailed bar -- under a normal
approximation, +/-1.5 SE brackets only ~87% of a stable distribution,
leaving ~13% outside it by chance alone. Given this project's "never
present a noisy number as a verdict" principle, `NOISE_THRESHOLD_SE_MULTIPLIER`
is set to **2.0** instead, which brings the single-check false-positive
rate down to roughly 4-7% (close to a conventional ~95% confidence
check), at a real cost in detection power: a genuine, sustained +50%
rate increase over a 10-game window is only caught some of the time
(see `pipeline/tests/test_label_stability.py` and the owner's Phase 2b
review notes for the full detection-rate table across spike sizes and
multipliers). Hockey counting stats over 10 games are genuinely noisy --
this threshold is deliberately conservative about calling that noise a
"trend," not a promise that it will catch every real hot or cold
stretch quickly.

**"Too few events to call a trend."** The same simulation that justified
the multiplier also showed that at a low enough event count, the test
has essentially no power at all: even a wildly unrealistic spike (+80%)
is detected only a few percent of the time, and the false-positive rate
itself becomes erratic (a side effect of Poisson's discreteness at tiny
counts, where the noise estimate is computed from the same tiny observed
count it's judging). Reporting "no clear change" in that regime would be
dishonest -- it reads as "checked, no real change" when the honest
answer is "we don't have enough signal to say anything at all." Below
`POISSON_MIN_EVENTS_FOR_TREND_POWER` raw events (for a Poisson-model
stat) or `BINOMIAL_MIN_TRIALS_FOR_TREND_POWER` trials (for save
percentage) in the rolling window, `classify_direction` returns the
`insufficient_power` status instead of ever computing a direction. This
most often shows up for `points_per_60` on lower-ice-time players --
exactly the case the owner's review called out -- and rarely for
`shots_per_60`/`hits_per_60`/`blocked_shots_per_60`/`gaa`/`save_pct`,
which accumulate much larger counts over a 10-game window.
"""

from __future__ import annotations

from dataclasses import dataclass

from wingdex_pipeline.metrics.rates import RatioStatSpec, sum_components

# How many games the rolling window should contain before a trend is
# evaluated at all. Also used by player_metrics.py to size the window
# itself (own_games[-ROLLING_WINDOW_GAMES:]) -- defined here, not there,
# because this module is what actually enforces the gate (see
# MIN_ROLLING_GAMES_FOR_TREND / classify_direction below).
ROLLING_WINDOW_GAMES = 10

# A rolling window with fewer than this many games is not a "last 10
# games" sample at all -- it's whatever a player's short season (or a
# late call-up, or a recent return from injury) happens to provide. Such
# a player gets an honest "not enough games yet" status instead of a
# direction computed from, say, 2 games.
MIN_ROLLING_GAMES_FOR_TREND = ROLLING_WINDOW_GAMES

# See the module docstring: 2.0 standard errors, chosen for a ~4-7%
# single-check false-positive rate rather than the much looser ~13-17%
# that 1.5 actually gives at realistic event counts.
NOISE_THRESHOLD_SE_MULTIPLIER = 2.0

POISSON_CONTINUITY_CORRECTION = 0.5
AGRESTI_COULL_PSEUDO_SUCCESSES = 2

# Below these raw counts (events for a Poisson-model stat, trials for a
# binomial one), a trend check has essentially no power to detect even a
# large, realistic rate change -- see the module docstring and the
# owner's Phase 2b review notes for the Monte Carlo table these were
# chosen from. At NOISE_THRESHOLD_SE_MULTIPLIER=2.0: 6 Poisson events is
# roughly where a genuine +80% spike's detection rate first climbs past
# ~20% (it's ~12% or less below that, and the false-positive rate itself
# is erratic down there due to Poisson's discreteness at tiny counts); 60
# binomial trials is the analogous point for save percentage, though in
# practice a goalie's 10-game rolling window almost always has far more
# than 60 shots against, so this gate rarely binds for save_pct.
POISSON_MIN_EVENTS_FOR_TREND_POWER = 6
BINOMIAL_MIN_TRIALS_FOR_TREND_POWER = 60

Direction = str  # "up" | "down" | "no_clear_change"
TrendStatus = str  # "ok" | "insufficient_games" | "insufficient_power" | "no_data" | "not_applicable"

NOT_ENOUGH_GAMES_LABEL = "not enough games yet"
TOO_FEW_EVENTS_LABEL = "too few events to call a trend"

# Wording varies by stat *category*, not by stat key, so this stays
# data-driven against config/leagues.json's categories instead of
# special-casing individual stat names. "puck_management" (the
# giveaway/takeaway differential) is deliberately absent: that stat
# never gets a directional label at all, up or down, because framing a
# raw-count swing as a trend risks exactly the good/bad judgment this
# project avoids for a scorer-dependent stat.
DIRECTION_LABELS: dict[str, dict[Direction, str]] = {
    "production": {
        "up": "trending up",
        "down": "trending down",
        "no_clear_change": "no clear change",
    },
    "goaltending": {
        "up": "trending up",
        "down": "trending down",
        "no_clear_change": "no clear change",
    },
    "activity": {
        "up": "more active",
        "down": "less active",
        "no_clear_change": "no clear change",
    },
}


@dataclass(frozen=True)
class TrendResult:
    """What classify_direction decided, and why a direction might be
    absent. `status` tells a caller (or the site, eventually) *which*
    kind of "no direction" this is -- never assigned at all for this
    category (`not_applicable`), too few games to say anything
    (`insufficient_games`), enough games but not enough underlying
    events/trials for the test to have any real power
    (`insufficient_power`), missing/degenerate underlying data despite
    enough games (`no_data`), or genuinely evaluated (`ok`, in which case
    `direction` is one of "up"/"down"/"no_clear_change").
    """

    status: TrendStatus
    direction: Direction | None
    direction_label: str | None


@dataclass(frozen=True)
class NoiseEstimate:
    """The rolling window's own noise estimate, plus whether that window
    even has enough raw signal for a trend check to be worth running at
    all. `se` is None only when the estimate couldn't be computed (e.g.
    zero exposure); `has_power` is a separate, blunter question --
    "even granting a noise estimate exists, is the underlying count big
    enough that this test could plausibly tell a real change from
    chance" -- see POISSON_MIN_EVENTS_FOR_TREND_POWER /
    BINOMIAL_MIN_TRIALS_FOR_TREND_POWER above.
    """

    se: float | None
    has_power: bool


def poisson_rate_se(events: float, exposure: float, scale: float = 1.0) -> float | None:
    """Standard error of a `count / exposure * scale` rate, modeling the
    count as Poisson. None if `exposure` is zero or negative (nothing to
    divide by). See the module docstring for why a continuity correction
    is added before the square root.
    """
    if exposure is None or exposure <= 0:
        return None
    effective_events = events + POISSON_CONTINUITY_CORRECTION
    return (effective_events**0.5) / exposure * scale


def binomial_rate_se(successes: float, trials: float) -> float | None:
    """Standard error of a `successes / trials` proportion (e.g. save
    percentage), using the Agresti-Coull small-sample adjustment. Never
    None -- even zero trials produces a (wide, honest) estimate rather
    than an undefined one, since the pseudo-counts always make the
    adjusted denominator positive. See the module docstring.
    """
    pseudo = AGRESTI_COULL_PSEUDO_SUCCESSES
    adjusted_trials = trials + 2 * pseudo
    adjusted_p = (successes + pseudo) / adjusted_trials
    return (adjusted_p * (1 - adjusted_p) / adjusted_trials) ** 0.5


def noise_estimate_from_sums(
    numerator_sum: float, denominator_sum: float, spec: RatioStatSpec
) -> NoiseEstimate:
    """The same noise estimate `rolling_window_noise_estimate` computes,
    but from already-summed numerator/denominator totals rather than a
    list of per-game dicts. Factored out so `metrics/career.py` can reuse
    the exact same formula and power floor for a career baseline's own
    noise (summed across many prior *seasons*, not games) without
    needing the underlying per-game rows -- a career baseline file
    stores the sums it needs for this directly (see career.py), not a
    full per-season row dump.
    """
    if spec.noise_model == "binomial":
        se = binomial_rate_se(numerator_sum, denominator_sum)
        has_power = denominator_sum >= BINOMIAL_MIN_TRIALS_FOR_TREND_POWER
    else:
        se = poisson_rate_se(numerator_sum, denominator_sum, spec.scale)
        has_power = numerator_sum >= POISSON_MIN_EVENTS_FOR_TREND_POWER
    return NoiseEstimate(se=se, has_power=has_power)


def rolling_window_noise_estimate(games: list[dict], spec: RatioStatSpec) -> NoiseEstimate:
    """The noise estimate (and power check) to use for `spec`'s stat,
    computed from the actual event counts and exposure (TOI, or
    shots-against for save_pct) in `games` -- normally the rolling
    window. Dispatches to the Poisson or binomial estimator above based
    on `spec.noise_model`.
    """
    numerator_sum, denominator_sum = sum_components(games, spec)
    return noise_estimate_from_sums(numerator_sum, denominator_sum, spec)


def classify_direction(
    rolling_value: float | None,
    season_value: float | None,
    *,
    noise: NoiseEstimate | None,
    category: str,
    rolling_games_count: int,
    min_rolling_games: int = MIN_ROLLING_GAMES_FOR_TREND,
) -> TrendResult:
    """Decide this stat's trend status/direction/label. See `TrendResult`
    for what each status means, and the module docstring for how `noise`
    should have been computed (`rolling_window_noise_estimate`).

    `min_rolling_games` defaults to this module's own NHL-sized
    ROLLING_WINDOW_GAMES (10), but callers building a league whose
    rolling window is a different size (Phase B: PWHL's `window_games`,
    3 -- see config/leagues.json and league_config.window_games) must
    pass that league's own window size here, so "not enough games yet"
    means the same thing as the window those same callers actually
    sliced `own_games` to.
    """
    if category not in DIRECTION_LABELS:
        return TrendResult("not_applicable", None, None)

    if rolling_games_count < min_rolling_games:
        return TrendResult("insufficient_games", None, NOT_ENOUGH_GAMES_LABEL)

    if rolling_value is None or season_value is None or noise is None or not noise.se:
        return TrendResult("no_data", None, None)

    if not noise.has_power:
        return TrendResult("insufficient_power", None, TOO_FEW_EVENTS_LABEL)

    gap = rolling_value - season_value
    threshold = NOISE_THRESHOLD_SE_MULTIPLIER * noise.se

    direction: Direction
    if gap > threshold:
        direction = "up"
    elif gap < -threshold:
        direction = "down"
    else:
        direction = "no_clear_change"

    return TrendResult("ok", direction, DIRECTION_LABELS[category][direction])
