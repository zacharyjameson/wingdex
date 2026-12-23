"""Early-read percentiles via shrinkage: a honest way to answer "where
does he stand" after 1-3 games instead of either (a) showing a precise-
looking percentile built on almost no data, or (b) hiding the stat
entirely until a player clears the full-season `min_sample` bar.

**The idea, in plain language.** A player's observed rate after a
handful of games is a mix of his true underlying level and a lot of
luck -- the smaller the sample, the more luck dominates. Shrinkage
estimation blends his own small sample with a sensible default (the
position-pool's own mean rate this season) in proportion to how much
real data he actually has: almost all prior, almost no observed, at
tiny exposure; almost all observed, almost no prior, once his own
sample is large. This is the standard statistical idea of "regression
to the mean" turned into an actual estimate, not just a warning label --
the same reasoning already described informally in docs/METRICS.md's
"Regression to the mean" bullet.

**The formula.** For a rate stat `numerator / denominator * scale`
(exactly a `metrics.rates.RatioStatSpec`'s own shape -- see
`shrink_rate` below), with the position-pool's mean rate as `prior_rate`
and a per-stat prior strength `k` (in the SAME unit as `denominator`,
e.g. seconds of ice time for a per-60 stat, games for a per-game stat,
shots against for save percentage):

    shrunk_rate = (numerator + prior_rate/scale * k) / (denominator + k) * scale

This is the direct generalization of the familiar "add k pseudo-events
at the prior rate" shrinkage estimator (the same mechanism as a Beta-
Binomial posterior mean, or Laplace/"add-one" smoothing, just with a
tunable pseudo-count instead of a fixed one): `prior_rate/scale * k` is
exactly how many numerator events `k` units of denominator WOULD have
produced at the prior rate, so adding it to both the observed numerator
and (via `k` itself) the observed denominator is mathematically
identical to having started the season with `k` units of "average"
exposure already banked.

**Two properties this is deliberately built to have** (and
`pipeline/tests/test_shrinkage.py` locks both):
- **Converges to the raw ratio-of-sums rate as `denominator` grows large
  relative to `k`** -- `k` becomes negligible next to a real season's
  worth of exposure, so an established player's shrunk estimate is
  practically indistinguishable from his real rate. This is why the
  ESTABLISHED confidence tier (see `metrics/confidence.py`) doesn't
  need to show a shrunk number explicitly: it would print the same
  value its raw percentile already uses.
- **Converges to `prior_rate` as `denominator` shrinks toward zero** --
  a player with no real exposure yet is shown as exactly average,
  which is the honest, information-free starting point, not a
  confident-looking extreme pulled from one noisy shift.

**Choosing `k` per stat (not one global constant).** A rarer, noisier
event (goals, save percentage) needs MORE pseudo-exposure before its
own small sample is trusted over the prior than a more common, steadier
one (shots on goal, which accumulate several times per game) -- `k`
is literally "how much exposure it takes before this specific stat's
own signal starts to dominate the prior." Per-stat `k` values live in
`config/leagues.json`'s `stat_definitions[].shrinkage_k` (+
`shrinkage_k_unit`, one of "toi_minutes"/"games"/"shots" -- see
`k_in_denominator_units` below for the unit conversion), not hardcoded
here, so they can be tuned without a code change -- and because they are
genuinely a product/statistics judgment call, not a law of nature.
**PROVISIONAL, not owner-locked**: chosen by reasoning about each
stat's typical event rate (see docs/METRICS.md's shrinkage writeup for
the full table and reasoning), not fit against real data the way the
style thresholds were -- flag for a real-data check before public
launch, the same posture as `style.py`'s `defensive_black_hole`
threshold.

**The position-pool prior.** `prior_rate` is the arithmetic mean of a
pool of peer rates -- in practice, the SAME pool already built for
established-tier ranking (`player_metrics.build_pool`) wherever it's
non-empty, so the prior itself is anchored to players with a real,
full season of evidence rather than other early-read players' own
noisy numbers. See `metrics/confidence.py` and `player_metrics.py` for
how the broader early-read peer pool (anyone above the small exposure
floor, each ranked by their OWN shrunk value) is built separately for
the percentile LOOKUP -- `pool_mean` below is only ever used for the
PRIOR, a different pool than the one a shrunk value gets ranked
against.
"""

from __future__ import annotations

from wingdex_pipeline.metrics.rates import RatioStatSpec

SECONDS_PER_MINUTE = 60.0

# shrinkage_k_unit values from config/leagues.json's stat_definitions.
UNIT_TOI_MINUTES = "toi_minutes"
UNIT_GAMES = "games"
UNIT_SHOTS = "shots"

KNOWN_SHRINKAGE_UNITS = frozenset({UNIT_TOI_MINUTES, UNIT_GAMES, UNIT_SHOTS})


def k_in_denominator_units(k: float, unit: str) -> float:
    """Convert a config-authored `k` (in `unit`, one of "toi_minutes" /
    "games" / "shots") into the same unit as the stat's own
    `RatioStatSpec.denominator_field` -- seconds for a TOI-denominated
    stat (per-60 rates and GAA), or a direct passthrough for a stat
    whose denominator is already games or shots. Raises on an unknown
    unit rather than silently guessing, since a typo in
    `shrinkage_k_unit` would otherwise produce a wrong-by-a-constant-
    factor shrinkage strength with no error at all.
    """
    if unit == UNIT_TOI_MINUTES:
        return k * SECONDS_PER_MINUTE
    if unit in (UNIT_GAMES, UNIT_SHOTS):
        return k
    raise ValueError(f"unknown shrinkage_k_unit {unit!r}; expected one of {sorted(KNOWN_SHRINKAGE_UNITS)}")


def pool_mean(pool: list[float]) -> float | None:
    """Arithmetic mean of a pool of already-computed peer rates -- the
    shrinkage PRIOR (see module docstring), never itself a percentile
    computation. None for an empty pool (nothing to anchor a prior to;
    callers must handle this, e.g. by falling back to the early-read
    pool's own mean -- see player_metrics.py).
    """
    if not pool:
        return None
    return sum(pool) / len(pool)


def shrink_rate(
    numerator_sum: float,
    denominator_sum: float,
    *,
    prior_rate: float,
    k_denominator_units: float,
    scale: float,
) -> float | None:
    """The shrunk rate estimate -- see module docstring for the formula
    and its two convergence properties. None only when the effective
    (real + pseudo) denominator is non-positive, which can't happen for
    a non-negative `k_denominator_units` unless both the real
    denominator and k are zero -- defensive, not expected in practice
    since every caller passes a positive k.
    """
    effective_denominator = denominator_sum + k_denominator_units
    if effective_denominator <= 0:
        return None
    prior_numerator_equivalent = (
        (prior_rate / scale) * k_denominator_units if scale else (prior_rate * k_denominator_units)
    )
    return round((numerator_sum + prior_numerator_equivalent) / effective_denominator * scale, 3)


def shrink_peer_row(
    peer_row: dict,
    spec: RatioStatSpec,
    *,
    prior_rate: float,
    k_denominator_units: float,
) -> float | None:
    """Convenience wrapper: shrink ONE season-aggregate peer row (using
    a `metrics.rates.PEER_RATE_SPECS`/`GOALIE_PEER_RATE_SPECS` spec,
    whose field names match the peer table, not the per-game schema).
    Reuses `rates.sum_components` by treating the single row as a
    one-item "games" list -- summing one dict's own fields returns
    exactly that row's own totals, the same building block the rolling
    window already uses for N games applied to a window of one season.
    """
    from wingdex_pipeline.metrics.rates import sum_components

    numerator_sum, denominator_sum = sum_components([peer_row], spec)
    return shrink_rate(
        numerator_sum,
        denominator_sum,
        prior_rate=prior_rate,
        k_denominator_units=k_denominator_units,
        scale=spec.scale,
    )
