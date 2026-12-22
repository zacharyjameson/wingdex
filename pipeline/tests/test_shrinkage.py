from __future__ import annotations

import pytest

from wingdex_pipeline.metrics.rates import PEER_RATE_SPECS
from wingdex_pipeline.metrics.shrinkage import (
    k_in_denominator_units,
    pool_mean,
    shrink_peer_row,
    shrink_rate,
)


class TestKInDenominatorUnits:
    def test_toi_minutes_converts_to_seconds(self) -> None:
        assert k_in_denominator_units(10, "toi_minutes") == 600

    def test_games_passes_through(self) -> None:
        assert k_in_denominator_units(6, "games") == 6

    def test_shots_passes_through(self) -> None:
        assert k_in_denominator_units(150, "shots") == 150

    def test_unknown_unit_raises(self) -> None:
        with pytest.raises(ValueError):
            k_in_denominator_units(5, "fortnights")


class TestPoolMean:
    def test_empty_pool_is_none(self) -> None:
        assert pool_mean([]) is None

    def test_mean_of_pool(self) -> None:
        assert pool_mean([1.0, 2.0, 3.0]) == 2.0


class TestShrinkRate:
    def test_known_value_per_60(self) -> None:
        # 2 points in 600s (10 min), prior_rate=1.0 pts/60, k=3600s (60
        # min) of prior strength, scale=3600 (per-60).
        # prior numerator equivalent = (1.0/3600)*3600 = 1.0
        # shrunk = (2 + 1.0) / (600 + 3600) * 3600 = 3.0/4200*3600 = 2.571...
        result = shrink_rate(2, 600, prior_rate=1.0, k_denominator_units=3600, scale=3600.0)
        assert result == round(3.0 / 4200 * 3600, 3)

    def test_known_value_per_game(self) -> None:
        # 4 points in 2 games, prior_rate=0.5 pts/game, k=6 games.
        # prior numerator equivalent = 0.5*6 = 3.0
        # shrunk = (4+3.0)/(2+6)*1.0 = 7/8 = 0.875
        result = shrink_rate(4, 2, prior_rate=0.5, k_denominator_units=6, scale=1.0)
        assert result == 0.875

    def test_converges_to_raw_rate_at_large_exposure(self) -> None:
        # A huge sample (k negligible next to it) should barely be
        # moved by a modest prior strength -- the whole point of
        # shrinkage disappearing once there's plenty of real data.
        numerator, denominator = 5000.0, 1_000_000.0
        raw_rate = numerator / denominator * 3600.0
        shrunk = shrink_rate(
            numerator, denominator, prior_rate=1.0, k_denominator_units=120 * 60, scale=3600.0
        )
        assert shrunk is not None
        assert abs(shrunk - raw_rate) < 0.2

    def test_converges_to_prior_at_tiny_exposure(self) -> None:
        # Zero real exposure: the shrunk estimate should be exactly the
        # prior rate -- the honest "we know nothing yet, assume average"
        # starting point.
        shrunk = shrink_rate(0, 0, prior_rate=2.5, k_denominator_units=600, scale=3600.0)
        assert shrunk == 2.5

    def test_one_shift_barely_moves_off_the_prior(self) -> None:
        # One lucky point in a single very-short shift should NOT swing
        # the estimate anywhere close to the (absurd) raw single-shift
        # rate -- that's the whole reason shrinkage exists.
        one_shift_seconds = 60  # 1 minute
        prior = 2.0
        k = 120 * 60  # 120 minutes, in seconds
        shrunk = shrink_rate(1, one_shift_seconds, prior_rate=prior, k_denominator_units=k, scale=3600.0)
        # raw single-shift rate would be 1 / one_shift_seconds * 3600.0 == 60.0, absurd
        assert shrunk is not None
        assert shrunk < 3.0  # nowhere near the raw 60.0
        assert shrunk > prior  # but did move up off the prior, a little

    def test_zero_k_and_zero_denominator_returns_none(self) -> None:
        assert shrink_rate(0, 0, prior_rate=1.0, k_denominator_units=0, scale=3600.0) is None


class TestShrinkPeerRow:
    def test_uses_peer_row_field_names(self) -> None:
        peer_row = {"points": 3, "toi_seconds": 1200}
        spec = PEER_RATE_SPECS["points_per_60"]
        result = shrink_peer_row(peer_row, spec, prior_rate=1.5, k_denominator_units=3600)
        # numerator=3, denominator=1200, prior numerator equiv=(1.5/3600)*3600=1.5
        # shrunk = (3+1.5)/(1200+3600)*3600 = 4.5/4800*3600 = 3.375
        assert result == 3.375

    def test_missing_fields_treated_as_zero(self) -> None:
        peer_row = {"toi_seconds": 100}
        spec = PEER_RATE_SPECS["points_per_60"]
        result = shrink_peer_row(peer_row, spec, prior_rate=2.0, k_denominator_units=100)
        assert result is not None
