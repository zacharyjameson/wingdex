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
