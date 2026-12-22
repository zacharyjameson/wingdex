from __future__ import annotations

from wingdex_pipeline.metrics.confidence import (
    TIER_EARLY_READ,
    TIER_ESTABLISHED,
    TIER_INSUFFICIENT,
    TIER_SETTLING,
    classify_confidence_tier,
    tiered_percentile,
)


class TestClassifyConfidenceTier:
    FLOOR = 300
    THRESHOLD = 9000
    FRACTION = 0.5

    def test_below_floor_is_insufficient(self) -> None:
        assert (
            classify_confidence_tier(
                100, floor=self.FLOOR, established_threshold=self.THRESHOLD, settling_fraction=self.FRACTION
            )
            == TIER_INSUFFICIENT
        )

    def test_at_floor_is_early_read(self) -> None:
        assert (
            classify_confidence_tier(
                self.FLOOR,
                floor=self.FLOOR,
                established_threshold=self.THRESHOLD,
                settling_fraction=self.FRACTION,
            )
            == TIER_EARLY_READ
        )

    def test_just_below_settling_cutoff_is_early_read(self) -> None:
        assert (
            classify_confidence_tier(
                4499, floor=self.FLOOR, established_threshold=self.THRESHOLD, settling_fraction=self.FRACTION
            )
            == TIER_EARLY_READ
        )

    def test_at_settling_cutoff_is_settling(self) -> None:
        assert (
            classify_confidence_tier(
                4500, floor=self.FLOOR, established_threshold=self.THRESHOLD, settling_fraction=self.FRACTION
            )
            == TIER_SETTLING
        )

    def test_just_below_threshold_is_settling(self) -> None:
        assert (
            classify_confidence_tier(
                8999, floor=self.FLOOR, established_threshold=self.THRESHOLD, settling_fraction=self.FRACTION
            )
            == TIER_SETTLING
        )

    def test_at_threshold_is_established(self) -> None:
        assert (
            classify_confidence_tier(
                9000, floor=self.FLOOR, established_threshold=self.THRESHOLD, settling_fraction=self.FRACTION
            )
            == TIER_ESTABLISHED
        )

    def test_above_threshold_is_established(self) -> None:
        assert (
            classify_confidence_tier(
                50000, floor=self.FLOOR, established_threshold=self.THRESHOLD, settling_fraction=self.FRACTION
            )
            == TIER_ESTABLISHED
        )

    def test_none_threshold_means_anything_past_floor_is_established(self) -> None:
        assert (
            classify_confidence_tier(301, floor=self.FLOOR, established_threshold=None, settling_fraction=0.5)
            == TIER_ESTABLISHED
        )


class TestTieredPercentile:
    def test_established_uses_raw_value_and_pool(self) -> None:
        result = tiered_percentile(
            tier=TIER_ESTABLISHED,
            raw_value=5.0,
            established_pool=[1.0, 2.0, 3.0, 4.0, 5.0],
            shrunk_value=999.0,  # must be ignored for this tier
            early_pool=[0.0],
            higher_is_better=True,
        )
        assert result == 90.0

    def test_early_read_uses_shrunk_value_and_early_pool(self) -> None:
        result = tiered_percentile(
            tier=TIER_EARLY_READ,
            raw_value=999.0,  # must be ignored for this tier
            established_pool=[0.0],
            shrunk_value=2.0,
            early_pool=[1.0, 2.0, 3.0, 4.0],
            higher_is_better=True,
        )
        assert result == 37.5

    def test_settling_also_uses_shrunk_value_and_early_pool(self) -> None:
        result = tiered_percentile(
            tier=TIER_SETTLING,
            raw_value=999.0,
            established_pool=[0.0],
            shrunk_value=2.0,
            early_pool=[1.0, 2.0, 3.0, 4.0],
            higher_is_better=True,
        )
        assert result == 37.5

    def test_lower_is_better_flips_either_path(self) -> None:
        established = tiered_percentile(
            tier=TIER_ESTABLISHED,
            raw_value=1.0,
            established_pool=[1.0, 2.0, 3.0, 4.0, 5.0],
            shrunk_value=None,
            early_pool=[],
            higher_is_better=False,
        )
        assert established == 90.0  # lowest value, lower_is_better -> top percentile

    def test_insufficient_tier_is_none(self) -> None:
        assert (
            tiered_percentile(
                tier=TIER_INSUFFICIENT,
                raw_value=5.0,
                established_pool=[1.0, 2.0],
                shrunk_value=5.0,
                early_pool=[1.0, 2.0],
                higher_is_better=True,
            )
            is None
        )

    def test_established_with_empty_pool_is_none(self) -> None:
        assert (
            tiered_percentile(
                tier=TIER_ESTABLISHED,
                raw_value=5.0,
                established_pool=[],
                shrunk_value=5.0,
                early_pool=[1.0],
                higher_is_better=True,
            )
            is None
        )

    def test_early_read_with_no_shrunk_value_is_none(self) -> None:
        assert (
            tiered_percentile(
                tier=TIER_EARLY_READ,
                raw_value=5.0,
                established_pool=[1.0],
                shrunk_value=None,
                early_pool=[1.0, 2.0],
                higher_is_better=True,
            )
            is None
        )
