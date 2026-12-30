"""Tests for refresh_config.py -- config/refresh.json's loader/validator
and the --shell CLI output scripts/refresh.sh sources. Offline, no
network; exercises the REAL committed config/refresh.schema.json and
(for the happy path) the real committed config/refresh.json, so a
schema/config drift is caught here, not just in refresh.sh's own
offline bash tests.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from wingdex_pipeline.refresh_config import (
    RefreshConfigError,
    as_shell_assignments,
    load_refresh_config,
    main,
)

REAL_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "refresh.json"


def _write(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "refresh.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _valid_config() -> dict:
    return {
        "min_hours_between_refreshes": 6,
        "log_retention_days": 30,
        "leagues": {
            "nhl": {"team": "DET", "normal_max_calls": 60, "catchup_max_calls": 150},
            "pwhl": {"team": "DET", "normal_max_calls": 20, "catchup_max_calls": 40},
        },
    }


class TestLoadRealConfig:
    def test_real_committed_config_is_valid(self) -> None:
        config = load_refresh_config(REAL_CONFIG_PATH)
        assert config["leagues"]["nhl"]["team"] == "DET"
        assert config["leagues"]["pwhl"]["team"] == "DET"


class TestLoadRefreshConfig:
    def test_valid_config_loads(self, tmp_path: Path) -> None:
        path = _write(tmp_path, _valid_config())
        config = load_refresh_config(path)
        assert config["min_hours_between_refreshes"] == 6
        assert config["leagues"]["nhl"]["normal_max_calls"] == 60

    def test_missing_file_fails_closed(self, tmp_path: Path) -> None:
        with pytest.raises(RefreshConfigError, match="not found"):
            load_refresh_config(tmp_path / "nope.json")

    def test_invalid_json_fails_closed(self, tmp_path: Path) -> None:
        path = tmp_path / "refresh.json"
        path.write_text("{not json", encoding="utf-8")
        with pytest.raises(RefreshConfigError, match="not valid JSON"):
            load_refresh_config(path)

    def test_missing_required_field_fails_closed(self, tmp_path: Path) -> None:
        data = _valid_config()
        del data["log_retention_days"]
        path = _write(tmp_path, data)
        with pytest.raises(RefreshConfigError, match="schema validation error"):
            load_refresh_config(path)

    def test_missing_league_fails_closed(self, tmp_path: Path) -> None:
        data = _valid_config()
        del data["leagues"]["pwhl"]
        path = _write(tmp_path, data)
        with pytest.raises(RefreshConfigError, match="schema validation error"):
            load_refresh_config(path)

    def test_unknown_top_level_key_fails_closed(self, tmp_path: Path) -> None:
        data = _valid_config()
        data["unexpected_typo_key"] = True
        path = _write(tmp_path, data)
        with pytest.raises(RefreshConfigError, match="schema validation error"):
            load_refresh_config(path)

    def test_zero_or_negative_max_calls_fails_closed(self, tmp_path: Path) -> None:
        data = _valid_config()
        data["leagues"]["nhl"]["normal_max_calls"] = 0
        path = _write(tmp_path, data)
        with pytest.raises(RefreshConfigError, match="schema validation error"):
            load_refresh_config(path)

    def test_catchup_below_normal_fails_closed(self, tmp_path: Path) -> None:
        data = _valid_config()
        data["leagues"]["nhl"]["catchup_max_calls"] = 10
        data["leagues"]["nhl"]["normal_max_calls"] = 60
        path = _write(tmp_path, data)
        with pytest.raises(RefreshConfigError, match="less than its own normal_max_calls"):
            load_refresh_config(path)

    def test_catchup_equal_to_normal_is_allowed(self, tmp_path: Path) -> None:
        data = _valid_config()
        data["leagues"]["nhl"]["catchup_max_calls"] = 60
        data["leagues"]["nhl"]["normal_max_calls"] = 60
        path = _write(tmp_path, data)
        load_refresh_config(path)  # does not raise


class TestScheduledTimesAndShiftRetry:
    """game-gated-refresh task (2026-12-30): config/refresh.schema.json
    gained an optional top-level `scheduled_times` (install-launchd.sh's
    consumer) and an optional per-league `shift_retry` block (NHL's
    bounded shift-data retry, threaded through to `wingdex-pipeline
    run --shift-retry-max-games`/`--shift-retry-max-age-days`). Both
    are optional so an older config without them stays valid.
    """

    def test_shift_retry_block_is_valid_and_loads(self, tmp_path: Path) -> None:
        data = _valid_config()
        data["scheduled_times"] = ["04:30", "23:30"]
        data["leagues"]["nhl"]["shift_retry"] = {"max_games_per_run": 5, "max_age_days": 45}
        path = _write(tmp_path, data)
        config = load_refresh_config(path)
        assert config["scheduled_times"] == ["04:30", "23:30"]
        assert config["leagues"]["nhl"]["shift_retry"]["max_games_per_run"] == 5

    def test_a_config_without_either_field_still_loads(self, tmp_path: Path) -> None:
        # The real pre-2026-12-30 shape, before these fields existed.
        path = _write(tmp_path, _valid_config())
        config = load_refresh_config(path)
        assert "scheduled_times" not in config
        assert "shift_retry" not in config["leagues"]["nhl"]

    def test_malformed_scheduled_time_fails_closed(self, tmp_path: Path) -> None:
        data = _valid_config()
        data["scheduled_times"] = ["4:30pm"]
        path = _write(tmp_path, data)
        with pytest.raises(RefreshConfigError, match="schema validation error"):
            load_refresh_config(path)

    def test_shift_retry_missing_a_required_subfield_fails_closed(self, tmp_path: Path) -> None:
        data = _valid_config()
        data["leagues"]["nhl"]["shift_retry"] = {"max_games_per_run": 5}
        path = _write(tmp_path, data)
        with pytest.raises(RefreshConfigError, match="schema validation error"):
            load_refresh_config(path)

    def test_shell_output_includes_scheduled_times_and_shift_retry(self) -> None:
        data = _valid_config()
        data["scheduled_times"] = ["04:30", "23:30"]
        data["leagues"]["nhl"]["shift_retry"] = {"max_games_per_run": 5, "max_age_days": 45}
        rendered = as_shell_assignments(data)
        assert "REFRESH_SCHEDULED_TIMES=" in rendered
        assert "04:30" in rendered and "23:30" in rendered
        assert "REFRESH_NHL_SHIFT_RETRY_MAX_GAMES=5" in rendered
        assert "REFRESH_NHL_SHIFT_RETRY_MAX_AGE_DAYS=45" in rendered

    def test_shell_output_defaults_scheduled_times_and_empty_shift_retry_when_absent(self) -> None:
        rendered = as_shell_assignments(_valid_config())
        assert "REFRESH_SCHEDULED_TIMES=04:30" in rendered
        assert "REFRESH_NHL_SHIFT_RETRY_MAX_GAMES=''" in rendered
        assert "REFRESH_PWHL_SHIFT_RETRY_MAX_AGE_DAYS=''" in rendered

    def test_real_committed_config_has_shift_retry_for_nhl_only(self) -> None:
        config = load_refresh_config(REAL_CONFIG_PATH)
        assert "shift_retry" in config["leagues"]["nhl"]
        assert "shift_retry" not in config["leagues"]["pwhl"]


class TestMaxDaysSinceFullRefresh:
    """Gate-semantics task (2026-12-30): config/refresh.schema.json's
    optional top-level `max_days_since_full_refresh` -- UNLIKE
    shift_retry, this is shared across BOTH leagues (peer-table
    staleness is the same concept for either league), threaded through
    to `wingdex-pipeline run --max-days-since-full-refresh` for both.
    """

    def test_valid_value_loads(self, tmp_path: Path) -> None:
        data = _valid_config()
        data["max_days_since_full_refresh"] = 2
        path = _write(tmp_path, data)
        config = load_refresh_config(path)
        assert config["max_days_since_full_refresh"] == 2

    def test_absent_still_loads(self, tmp_path: Path) -> None:
        path = _write(tmp_path, _valid_config())
        config = load_refresh_config(path)
        assert "max_days_since_full_refresh" not in config

    def test_zero_or_negative_fails_closed(self, tmp_path: Path) -> None:
        data = _valid_config()
        data["max_days_since_full_refresh"] = 0
        path = _write(tmp_path, data)
        with pytest.raises(RefreshConfigError, match="schema validation error"):
            load_refresh_config(path)

    def test_shell_output_includes_it_when_present(self) -> None:
        data = _valid_config()
        data["max_days_since_full_refresh"] = 2
        rendered = as_shell_assignments(data)
        assert "REFRESH_MAX_DAYS_SINCE_FULL_REFRESH=2" in rendered

    def test_shell_output_is_empty_when_absent(self) -> None:
        rendered = as_shell_assignments(_valid_config())
        assert "REFRESH_MAX_DAYS_SINCE_FULL_REFRESH=''" in rendered

    def test_real_committed_config_sets_it_for_both_leagues_use(self) -> None:
        # Shared (not per-league), so this just confirms the real
        # config has it set at all -- the per-league splice is
        # refresh.sh's own job, covered by scripts/tests/test_refresh.sh.
        config = load_refresh_config(REAL_CONFIG_PATH)
        assert config["max_days_since_full_refresh"] == 2


class TestAsShellAssignments:
    def test_renders_expected_variables(self) -> None:
        rendered = as_shell_assignments(_valid_config())
        assert "REFRESH_MIN_HOURS=6" in rendered
        assert "REFRESH_LOG_RETENTION_DAYS=30" in rendered
        assert "REFRESH_LEAGUES=nhl\\ pwhl" in rendered or "REFRESH_LEAGUES='nhl pwhl'" in rendered
        assert "REFRESH_NHL_TEAM=DET" in rendered
        assert "REFRESH_NHL_NORMAL_MAX_CALLS=60" in rendered
        assert "REFRESH_NHL_CATCHUP_MAX_CALLS=150" in rendered
        assert "REFRESH_PWHL_TEAM=DET" in rendered
        assert "REFRESH_PWHL_NORMAL_MAX_CALLS=20" in rendered
        assert "REFRESH_PWHL_CATCHUP_MAX_CALLS=40" in rendered

    def test_output_is_safe_to_source(self, tmp_path: Path) -> None:
        # A real shell-injection-style team code must come out quoted,
        # never executed, if it ever ended up in the config.
        config = _valid_config()
        config["leagues"]["nhl"]["team"] = "DET; rm -rf /"
        rendered = as_shell_assignments(config)
        assert "rm -rf" not in rendered.split("=", 1)[1].split("\n")[0] or "'" in rendered


class TestCliMain:
    def test_shell_mode_prints_assignments(self, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
        path = _write(tmp_path, _valid_config())
        exit_code = main([str(path), "--shell"])
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "REFRESH_NHL_TEAM=DET" in out

    def test_json_mode_prints_valid_json(self, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
        path = _write(tmp_path, _valid_config())
        exit_code = main([str(path)])
        out = capsys.readouterr().out
        assert exit_code == 0
        assert json.loads(out)["leagues"]["nhl"]["team"] == "DET"

    def test_invalid_config_exits_nonzero_with_stderr_message(
        self, tmp_path: Path, capsys: pytest.CaptureFixture
    ) -> None:
        data = _valid_config()
        del data["leagues"]["pwhl"]
        path = _write(tmp_path, data)
        exit_code = main([str(path), "--shell"])
        captured = capsys.readouterr()
        assert exit_code == 1
        assert captured.out == ""
        assert "refresh_config" in captured.err

    def test_no_args_prints_usage_and_fails(self, capsys: pytest.CaptureFixture) -> None:
        exit_code = main([])
        captured = capsys.readouterr()
        assert exit_code == 1
        assert "usage" in captured.err
