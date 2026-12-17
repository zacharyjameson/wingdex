"""Label-stability regression test, added per the owner's Phase 2 review.

The question this answers: for a player whose *true* underlying rate
never actually changes, how often does the trend label flip from one
night's pipeline run to the next just from ordinary game-to-game
sampling noise? A trustworthy label should flip rarely for a stable
player -- if it flips constantly, the label is reporting noise, not
signal, and fans will (rightly) stop trusting it.

This simulates a single "stable" forward across a 25-game stretch: a
fixed, never-changing true points-per-60 rate, with each game's point
total drawn from a Poisson distribution at that rate (the standard model
for a count of comparatively rare events -- see metrics/trend.py). Games
11 through 25 (15 evaluations, matching the owner's "after each of the
last ~15 games" request) each get a trend label from the rolling-10
window ending at that game versus the season-to-date value. Because
random.seed() is fixed, this is a deterministic regression test, not a
flaky one -- but it's exercising exactly the kind of data the real
pipeline will see.

A companion, non-committed analysis script (the one actually run to
choose the original NOISE_THRESHOLD_SE_MULTIPLIER = 1.5, and to compare
against the old between-player-spread threshold it replaced) produced,
over 300 simulated stable players, re-evaluated after every game across
a season:

    old threshold (0.5 * between-player population SD): ~29.4% of
      night-to-night re-evaluations flipped the label
    1.5 * within-player Poisson/binomial SE: ~3.7% flip rate
    2.0 * within-player Poisson/binomial SE: ~1.3% flip rate

**Important caveat, found during the owner's Phase 2b review:** this
"season flip rate" measures something gentler than it sounds.
Consecutive 10-game windows share 9 of their 10 games, so they're highly
correlated and rarely cross a threshold boundary from one night to the
next regardless of how loose the threshold is -- it is NOT the same as
"how often would a single trend check, looked at in isolation, be
wrong." That single-check false-positive rate was measured directly (by
Monte Carlo, independent single-window draws, not a correlated season
sequence) at a range of realistic event counts: ~13-17% at 1.5x, ~4-7%
at 2.0x. See metrics/trend.py's module docstring for the full
explanation. NOISE_THRESHOLD_SE_MULTIPLIER is 2.0 for that reason, not
because the season-flip number above changed -- the season-flip
simulation wasn't rerun at 2.0 given it was already understood to
measure the wrong question, but the 2.0 row from the *original* run
(~1.3%, which IS directly comparable to the 1.5 row's ~3.7% since both
used the same correlated-sequence method) is included for scale.

This test doesn't re-run that full comparison (no numpy/scipy in this
project's dependencies, and a 300-player Monte Carlo doesn't belong in
the regular test suite) -- it locks in a much smaller, deterministic
instance of the same question as an ongoing regression check, using a
point rate comfortably above POISSON_MIN_EVENTS_FOR_TREND_POWER so it's
actually exercising the direction math rather than mostly hitting
`insufficient_power` (that status has its own direct tests in
test_trend.py and test_player_metrics.py).
"""

from __future__ import annotations

import math
import random

from wingdex_pipeline.metrics.rates import SKATER_RATE_SPECS, ratio_of_sums
from wingdex_pipeline.metrics.trend import classify_direction, rolling_window_noise_estimate

ROLLING_WINDOW = 10
SEASON_GAMES = 25
TOI_SECONDS_PER_GAME = 1200  # 20 minutes -- a top-line forward
TRUE_POINTS_PER_60 = 4.5  # -> ~15 expected points per 10-game window,
# comfortably above POISSON_MIN_EVENTS_FOR_TREND_POWER (6) so this test
# exercises the "ok" direction math, not the insufficient_power gate.

# How often a label is allowed to flip, across the 14 transitions between
# the 15 evaluated games (11..25), before this test fails. Not zero --
# a stable player's rolling window WILL occasionally cross the noise
# threshold by chance alone, and a test that demanded zero flips would
# just be rewarding an over-conservative multiplier. This bound is loose
# on purpose: it's a regression guard against the estimator regressing
# back toward the old ~29% flip rate, not a tight statistical claim.
MAX_ALLOWED_FLIPS = 4


def _poisson(lam: float, rng: random.Random) -> int:
    # Knuth's algorithm; fine for the small lambdas used here.
    threshold = math.exp(-lam)
    k = 0
    p = 1.0
    while True:
        k += 1
        p *= rng.random()
        if p <= threshold:
            return k - 1


def _simulate_stable_player_games(seed: int) -> list[dict]:
    rng = random.Random(seed)
    lam_per_game = TRUE_POINTS_PER_60 * (TOI_SECONDS_PER_GAME / 3600.0)
    return [
        {"points": _poisson(lam_per_game, rng), "toi_seconds": TOI_SECONDS_PER_GAME}
        for _ in range(SEASON_GAMES)
    ]


def _labels_for_player(games: list[dict]) -> list[str | None]:
    spec = SKATER_RATE_SPECS["points_per_60"]
    labels: list[str | None] = []
    # Games 11..25 (15 evaluations): the first 10 games don't have a full
    # rolling window yet and are skipped, matching the "after each of
    # the last ~15 games" request.
    for i in range(ROLLING_WINDOW + 1, SEASON_GAMES + 1):
        season_games = games[:i]
        rolling_games = games[i - ROLLING_WINDOW : i]
        season_value = ratio_of_sums(season_games, spec)
        rolling_value = ratio_of_sums(rolling_games, spec)
        noise = rolling_window_noise_estimate(rolling_games, spec)
        result = classify_direction(
            rolling_value,
            season_value,
            noise=noise,
            category="production",
            rolling_games_count=len(rolling_games),
        )
        labels.append(result.direction)
    return labels


def _count_flips(labels: list[str | None]) -> int:
    return sum(1 for a, b in zip(labels, labels[1:], strict=False) if a != b)


class TestLabelStabilityForAStablePlayer:
    def test_flip_rate_stays_low_across_several_seeds(self) -> None:
        total_flips = 0
        total_transitions = 0
        for seed in range(10):
            games = _simulate_stable_player_games(seed)
            labels = _labels_for_player(games)
            # Games 11..25 is exactly 15 evaluations -- the "after each
            # of the last ~15 games" window the owner asked for.
            assert len(labels) == 15
            total_flips += _count_flips(labels)
            total_transitions += len(labels) - 1

        flip_rate = total_flips / total_transitions
        assert flip_rate < 0.15, (
            f"flip rate {flip_rate:.1%} is far higher than expected for a player whose "
            "true rate never changes -- the noise threshold may be too tight"
        )

    def test_a_single_stable_player_rarely_flips(self) -> None:
        games = _simulate_stable_player_games(seed=42)
        labels = _labels_for_player(games)
        assert len(labels) == 15
        assert _count_flips(labels) <= MAX_ALLOWED_FLIPS
