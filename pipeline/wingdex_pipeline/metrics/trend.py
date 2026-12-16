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
sample of his own games would wobble by chance." A league where
everyone happens to be bunched close together would produce a tiny
threshold (flagging every minor wiggle as a trend) completely
independent of how volatile a 10-game window actually is; a league with
a wide spread would produce a huge threshold regardless of sample size.
Those two questions have no necessary relationship, so this module now
estimates the rolling window's *own* sampling noise directly from its
underlying event counts and ice time, using the standard statistical
tools for exactly that:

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
  zero width (which would flag literally any nonzero value as a
  "trend"), we add a standard continuity correction
  (`POISSON_CONTINUITY_CORRECTION = 0.5`, i.e. treat zero observed
  events as carrying as much uncertainty as half an event would) before
  taking the square root. This is a well-known, conservative patch to
  small-count Poisson estimates, not a novel invention for this
  project.
- **Save percentage is modeled as binomial**, not Poisson -- it's a
  hit-or-miss rate (a shot is either saved or it isn't), not a count of
  rare events. The standard error of a binomial proportion is
  `sqrt(p*(1-p)/n)`. The same small-sample problem shows up here too: a
  shutout stretch (p=1) or a leaky one (p=0) would otherwise produce a
  zero-width threshold. We use the standard fix for this, the
  Agresti-Coull ("add two successes and two misses") adjustment
  (`AGRESTI_COULL_PSEUDO_SUCCESSES = 2`): compute p and n as if we'd
  seen two extra saves and two extra goals against beyond what actually
  happened. This is a textbook small-sample correction for binomial
  proportions, not a project-specific guess.
- **We only model the rolling window's own noise, not the season
  baseline's.** The season-with-this-team value is built from
  (almost always) more games than the 10-game rolling window -- it's
  the rolling window's own superset, in fact -- so its own sampling
  error is smaller and, as a deliberate simplification, treated as
  negligible next to the rolling window's. This keeps the estimator
  simple (one noise source, not two combined) without materially
  changing the result: the only case where the two windows are the same
  size is a player with 10 or fewer total games with this team, and
  that case is now handled explicitly anyway -- see
  `MIN_ROLLING_GAMES_FOR_TREND` below -- so it never reaches this
  estimate at all.

**The threshold multiplier.** A direction is only assigned when the
rolling-vs-season gap clears `NOISE_THRESHOLD_SE_MULTIPLIER` (1.5)
standard errors of the rolling window's own noise. Like the constant it
replaces, this is a judgment call, not a law of statistics -- it's
written down here, in the README, and nowhere else. 1.5 was chosen by
simulation (see the owner's Phase 2 review and
`pipeline/tests/test_label_stability.py`): for a player whose true rate
never actually changes, it cuts the false "flip" rate across a season's
worth of nightly re-evaluations roughly 8x versus the old between-player
threshold (which flagged a noise-only wiggle as a trend on ~29% of
nights), while still being sensitive enough to flag an actual, large,
sustained rate change some of the time rather than almost never (as a
stricter 2.0 multiplier was, in the same simulation). Hockey counting
stats over 10 games are genuinely noisy -- this threshold is deliberately
conservative about calling that noise a "trend," not a promise that it
will catch every real hot or cold stretch quickly.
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
# direction computed from, say, 2 games -- which is exactly the kind of
# precise-looking number from a tiny sample this project avoids
# elsewhere (see "limited sample" in player_metrics.py).
MIN_ROLLING_GAMES_FOR_TREND = ROLLING_WINDOW_GAMES

NOISE_THRESHOLD_SE_MULTIPLIER = 1.5

POISSON_CONTINUITY_CORRECTION = 0.5
AGRESTI_COULL_PSEUDO_SUCCESSES = 2

Direction = str  # "up" | "down" | "steady"
TrendStatus = str  # "ok" | "insufficient_games" | "no_data" | "not_applicable"

NOT_ENOUGH_GAMES_LABEL = "not enough games yet"

# Wording varies by stat *category*, not by stat key, so this stays
# data-driven against config/leagues.json's categories instead of
# special-casing individual stat names. "puck_management" (the
# giveaway/takeaway differential) is deliberately absent: that stat
# never gets a directional label at all, up or down, because framing a
# raw-count swing as a trend risks exactly the good/bad judgment this
# project avoids for a scorer-dependent stat.
DIRECTION_LABELS: dict[str, dict[Direction, str]] = {
    "production": {"up": "trending up", "down": "trending down", "steady": "steady"},
    "goaltending": {"up": "trending up", "down": "trending down", "steady": "steady"},
    "activity": {"up": "more active", "down": "less active", "steady": "steady"},
}


@dataclass(frozen=True)
class TrendResult:
    """What classify_direction decided, and why a direction might be
    absent. `status` tells a caller (or the site, eventually) *which*
    kind of "no direction" this is -- never assigned at all for this
    category (`not_applicable`), too few games to say anything
    (`insufficient_games`), missing/degenerate underlying data despite
    enough games (`no_data`), or genuinely evaluated (`ok`, in which case
    `direction` is one of "up"/"down"/"steady").
    """

    status: TrendStatus
    direction: Direction | None
    direction_label: str | None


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


def rolling_window_noise_se(games: list[dict], spec: RatioStatSpec) -> float | None:
    """The noise estimate to use for `spec`'s stat, computed from the
    actual event counts and exposure (TOI, or shots-against for
    save_pct) in `games` -- normally the rolling window. Dispatches to
    the Poisson or binomial estimator above based on `spec.noise_model`.
    """
    numerator_sum, denominator_sum = sum_components(games, spec)
    if spec.noise_model == "binomial":
        return binomial_rate_se(numerator_sum, denominator_sum)
    return poisson_rate_se(numerator_sum, denominator_sum, spec.scale)


def classify_direction(
    rolling_value: float | None,
    season_value: float | None,
    *,
    noise_se: float | None,
    category: str,
    rolling_games_count: int,
) -> TrendResult:
    """Decide this stat's trend status/direction/label. See `TrendResult`
    for what each status means, and the module docstring for how
    `noise_se` should have been computed (`rolling_window_noise_se`).
    """
    if category not in DIRECTION_LABELS:
        return TrendResult("not_applicable", None, None)

    if rolling_games_count < MIN_ROLLING_GAMES_FOR_TREND:
        return TrendResult("insufficient_games", None, NOT_ENOUGH_GAMES_LABEL)

    if rolling_value is None or season_value is None or not noise_se:
        return TrendResult("no_data", None, None)

    gap = rolling_value - season_value
    threshold = NOISE_THRESHOLD_SE_MULTIPLIER * noise_se

    direction: Direction
    if gap > threshold:
        direction = "up"
    elif gap < -threshold:
        direction = "down"
    else:
        direction = "steady"

    return TrendResult("ok", direction, DIRECTION_LABELS[category][direction])
