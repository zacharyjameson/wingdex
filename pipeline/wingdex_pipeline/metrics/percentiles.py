"""Percentile ranking within a position pool.

A percentile answers "what share of this player's qualified peers did he
perform at or below, this season?" -- the 70th percentile means he's
ahead of (or tied with) about 70% of the pool at that stat. It says
nothing about *how much* better or worse, only *where* in the pool he
sits -- two players separated by a huge percentile gap might have a tiny
real difference if everyone is bunched together, and vice versa.

**Ties.** Two players with the identical value must get the identical
percentile -- never an arbitrary ordering that makes one of them look
better than the other for no reason. We use the standard "mean rank"
convention: a tied value gets credit for *half* of the players tied with
it, as if it sat exactly in the middle of that tie group. Concretely,
for a pool of size n and a value v:

    percentile(v) = 100 * (count(x < v) + 0.5 * count(x == v)) / n

This matches the "average rank" / "fractional ranking" convention used
by, e.g., `scipy.stats.percentileofscore(kind="mean")` -- not a novel
scheme invented for this project.
"""

from __future__ import annotations

from collections.abc import Sequence


def percentile_rank(value: float, pool: Sequence[float]) -> float:
    """`value`'s percentile within `pool`. `pool` should already be
    filtered to players who meet the minimum-sample threshold for this
    stat (see player_metrics.py) -- this function doesn't know about
    thresholds, it just ranks whatever pool it's given. `value` is
    expected to be one of the pool's own members (the standard
    definition of "percentile rank within a group" -- not an external
    probe value).

    Raises ValueError on an empty pool rather than returning a
    meaningless number; callers (player_metrics.py) are expected to
    check `status` before calling this, not rely on this function to
    signal "no pool" via a sentinel return value.
    """
    if not pool:
        raise ValueError("pool must not be empty")
    less = sum(1 for v in pool if v < value)
    equal = sum(1 for v in pool if v == value)
    return round(100.0 * (less + 0.5 * equal) / len(pool), 1)
