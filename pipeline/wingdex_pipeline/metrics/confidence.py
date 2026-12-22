"""Confidence tiers: the plain-language badge that goes alongside an
early-read (shrinkage) percentile, so a reader is always told how much
to trust a number rather than being handed a precise-looking rank with
no sense of its sample size.

**Three tiers, one floor below them.** Given an actual exposure value
(TOI seconds for a skater, shots against for a goalie -- the same
`min_sample.actual` number already tracked today) and an "established"
threshold (the role's existing full-season `min_sample` value for a
season-scope read, or `metrics.style.MIN_STYLE_WINDOW_TOI_SECONDS` for
a last10-style window read -- see `metrics/style.py`):

- **below `floor`**: not even an early read -- too little exposure to
  mean anything (`TIER_INSUFFICIENT`). The existing `"limited_sample"`
  stat status / style status is reused for this case, unchanged in
  spirit: a single shift or a zero-shot relief appearance still shows
  nothing rather than a number dressed up as real.
- **`[floor, settling_fraction * threshold)`**: `TIER_EARLY_READ` --
  shown, but leaning heavily on the shrinkage prior; always paired with
  the "early read (N GP)" badge and, for style, the "provisional, may
  change as games are played" note.
- **`[settling_fraction * threshold, threshold)`**: `TIER_SETTLING` --
  shown, less heavily shrunk, still below the bar that's always applied
  the pre-shrinkage way.
- **`>= threshold`**: `TIER_ESTABLISHED` -- identical to today's
  pre-shrinkage `"ranked"` status: the percentile comes from the RAW
  value against the raw established-only pool, completely unchanged by
  this module. An established player's shrunk estimate would print the
  same number anyway (see `metrics/shrinkage.py`'s convergence
  property), so there's no reason to touch the existing, already-
  validated code path for this tier.

`floor`/`settling_fraction` come from `config/leagues.json`'s
`early_read` block (`league_config.early_read_config`) -- PROPOSED, not
yet owner-locked against real data, same posture as several other
not-yet-validated constants in this codebase (see that config key's own
`_comment`).
"""

from __future__ import annotations

from wingdex_pipeline.metrics.percentiles import percentile_rank

TIER_ESTABLISHED = "established"
TIER_SETTLING = "settling"
TIER_EARLY_READ = "early_read"
TIER_INSUFFICIENT = "insufficient"

ConfidenceTier = str  # one of the four TIER_* constants above


def classify_confidence_tier(
    actual_exposure: float,
    *,
    floor: float,
    established_threshold: float | None,
    settling_fraction: float,
) -> ConfidenceTier:
    """See module docstring for the four tiers and their boundaries.

    `established_threshold=None` (a league/role with no configured
    established bar at all -- doesn't happen for NHL/PWHL today, both
    set real numbers for every `min_sample` key) is treated as "no
    shrinkage tiering is meaningful here": anything clearing `floor` is
    `TIER_ESTABLISHED` outright, since there is no upper bar to measure
    against.
    """
    if actual_exposure < floor:
        return TIER_INSUFFICIENT
    if established_threshold is None:
        return TIER_ESTABLISHED
    if actual_exposure >= established_threshold:
        return TIER_ESTABLISHED
    settling_cutoff = established_threshold * settling_fraction
    if actual_exposure >= settling_cutoff:
        return TIER_SETTLING
    return TIER_EARLY_READ


def tiered_percentile(
    *,
    tier: ConfidenceTier,
    raw_value: float | None,
    established_pool: list[float],
    shrunk_value: float | None,
    early_pool: list[float],
    higher_is_better: bool,
) -> float | None:
    """ONE percentile computation, shared by every caller that needs a
    tier-aware percentile (`player_metrics.py`'s per-stat ranking AND
    `style.py`'s per-axis ranking) so the two can never silently
    disagree about how a tier maps to a number.

    - `TIER_ESTABLISHED`: the raw value against the raw, established-
      only pool -- EXACTLY today's pre-shrinkage computation, untouched.
    - `TIER_SETTLING` / `TIER_EARLY_READ`: the shrunk value against the
      broader early-read pool (every peer above the small exposure
      floor, each already ranked by their OWN shrunk value -- see
      `player_metrics.py`'s pool-building).
    - `TIER_INSUFFICIENT` (or any other value): None -- no percentile
      at all; callers are expected to have already decided this case
      shouldn't reach here (e.g. `status == "limited_sample"`).

    `None` if the relevant value or pool for the chosen path is
    missing/empty -- never a percentile computed from nothing. The
    higher-is-better flip is applied once, here, so every caller gets
    an already-oriented percentile (higher is always better) regardless
    of which tier/path produced it -- same convention as the rest of
    this codebase's percentiles.
    """
    if tier == TIER_ESTABLISHED:
        if raw_value is None or not established_pool:
            return None
        raw_percentile = percentile_rank(raw_value, established_pool)
    elif tier in (TIER_SETTLING, TIER_EARLY_READ):
        if shrunk_value is None or not early_pool:
            return None
        raw_percentile = percentile_rank(shrunk_value, early_pool)
    else:
        return None
    return raw_percentile if higher_is_better else round(100.0 - raw_percentile, 1)
