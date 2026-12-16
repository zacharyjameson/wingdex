from __future__ import annotations

import pytest

from wingdex_pipeline.models import parse_mmss_to_seconds, per_60


class TestParseMmssToSeconds:
    def test_typical_value(self) -> None:
        assert parse_mmss_to_seconds("12:26") == 12 * 60 + 26

    def test_zero(self) -> None:
        # Real observed value for a backup goalie who didn't play.
        assert parse_mmss_to_seconds("00:00") == 0

    def test_over_an_hour_total_game_toi(self) -> None:
        # Real observed value: a goalie's TOI across OT.
        assert parse_mmss_to_seconds("64:51") == 64 * 60 + 51

    def test_none_is_none(self) -> None:
        assert parse_mmss_to_seconds(None) is None

    def test_empty_string_is_none(self) -> None:
        assert parse_mmss_to_seconds("") is None

    def test_malformed_raises(self) -> None:
        with pytest.raises(ValueError):
            parse_mmss_to_seconds("not-a-time")

    def test_bad_seconds_component_raises(self) -> None:
        with pytest.raises(ValueError):
            parse_mmss_to_seconds("12:75")


class TestPer60:
    def test_typical_rate(self) -> None:
        # 30 points over exactly 10 hours (36000s) of TOI = 3.0 pts/60.
        assert per_60(30, 36000) == 3.0

    def test_none_total_is_none(self) -> None:
        assert per_60(None, 3600) is None

    def test_none_toi_is_none(self) -> None:
        assert per_60(5, None) is None

    def test_zero_toi_is_none_not_division_error(self) -> None:
        assert per_60(5, 0) is None

    def test_rounds_to_three_decimals(self) -> None:
        result = per_60(1, 3600 * 3)  # 1 point over 3 hours -> 1/3 per 60
        assert result == pytest.approx(0.333, abs=0.001)
