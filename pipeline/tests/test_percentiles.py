from __future__ import annotations

import pytest

from wingdex_pipeline.metrics.percentiles import percentile_rank


class TestPercentileRank:
    def test_lowest_value_in_pool(self) -> None:
        pool = [1.0, 2.0, 3.0, 4.0]
        # value=1.0: 0 strictly less, 1 equal -> 100*(0+0.5)/4 = 12.5
        assert percentile_rank(1.0, pool) == 12.5

    def test_highest_value_in_pool(self) -> None:
        pool = [1.0, 2.0, 3.0, 4.0]
        # value=4.0: 3 strictly less, 1 equal -> 100*(3+0.5)/4 = 87.5
        assert percentile_rank(4.0, pool) == 87.5

    def test_middle_value(self) -> None:
        pool = [1.0, 2.0, 3.0, 4.0]
        # value=3.0: 2 less, 1 equal -> 100*(2+0.5)/4 = 62.5
        assert percentile_rank(3.0, pool) == 62.5

    def test_tied_values_get_identical_percentile(self) -> None:
        # Two players tied at 2.0 in a pool of 4 must get the SAME
        # percentile -- the "mean rank" convention, not an arbitrary
        # ordering that would make one look better than the other.
        pool = [1.0, 2.0, 2.0, 3.0]
        # value=2.0: 1 less, 2 equal -> 100*(1 + 0.5*2)/4 = 100*2/4 = 50.0
        assert percentile_rank(2.0, pool) == 50.0

    def test_all_tied_gives_50th_percentile(self) -> None:
        pool = [5.0, 5.0, 5.0]
        # everyone tied: 0 less, 3 equal -> 100*(0+1.5)/3 = 50.0
        assert percentile_rank(5.0, pool) == 50.0

    def test_single_player_pool_is_50th_percentile(self) -> None:
        # A pool of exactly one qualifying player: he's neither above nor
        # below anyone else, so the only consistent answer is the middle.
        assert percentile_rank(7.0, [7.0]) == 50.0

    def test_empty_pool_raises(self) -> None:
        with pytest.raises(ValueError):
            percentile_rank(1.0, [])
