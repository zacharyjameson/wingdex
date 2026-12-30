"""Tests for contact_config.py -- config/contact.json's loader/validator
and the --check CLI mode scripts/refresh.sh and scripts/install-
launchd.sh use (User-Agent-contact task, 2026-12-30). Offline, no
network.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from wingdex_pipeline.contact_config import (
    ContactConfigError,
    contact_url,
    is_placeholder_contact,
    load_contact_config,
    main,
)
from wingdex_pipeline.io_paths import CONTACT_CONFIG_PATH


def _write(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "contact.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class TestLoadRealConfig:
    def test_real_committed_config_is_valid(self) -> None:
        config = load_contact_config(CONTACT_CONFIG_PATH)
        assert config["user_agent_contact_url"]
        assert config["placeholder_contact_url"]

    def test_real_committed_config_is_still_the_placeholder(self) -> None:
        # Documents the current, known-incomplete state as of this task
        # (the owner hasn't supplied a real contact URL yet) -- this
        # test is EXPECTED to start failing the day that's fixed, which
        # is the point: it'll force a conscious look at this file.
        assert is_placeholder_contact(CONTACT_CONFIG_PATH) is True


class TestLoadContactConfig:
    def test_missing_file_fails_closed(self, tmp_path: Path) -> None:
        with pytest.raises(ContactConfigError, match="not found"):
            load_contact_config(tmp_path / "nope.json")

    def test_invalid_json_fails_closed(self, tmp_path: Path) -> None:
        path = tmp_path / "contact.json"
        path.write_text("{not json", encoding="utf-8")
        with pytest.raises(ContactConfigError, match="not valid JSON"):
            load_contact_config(path)

    def test_missing_required_field_fails_closed(self, tmp_path: Path) -> None:
        path = _write(tmp_path, {"placeholder_contact_url": "https://example.invalid/x"})
        with pytest.raises(ContactConfigError, match="schema validation error"):
            load_contact_config(path)

    def test_unknown_key_fails_closed(self, tmp_path: Path) -> None:
        path = _write(
            tmp_path,
            {
                "placeholder_contact_url": "https://example.invalid/x",
                "user_agent_contact_url": "https://example.invalid/x",
                "typo_key": True,
            },
        )
        with pytest.raises(ContactConfigError, match="schema validation error"):
            load_contact_config(path)


class TestContactUrlAndPlaceholderCheck:
    def test_contact_url_returns_the_user_agent_value(self, tmp_path: Path) -> None:
        path = _write(
            tmp_path,
            {
                "placeholder_contact_url": "https://example.invalid/placeholder",
                "user_agent_contact_url": "https://real-project-page.example/contact",
            },
        )
        assert contact_url(path) == "https://real-project-page.example/contact"

    def test_is_placeholder_true_when_equal(self, tmp_path: Path) -> None:
        path = _write(
            tmp_path,
            {
                "placeholder_contact_url": "https://example.invalid/x",
                "user_agent_contact_url": "https://example.invalid/x",
            },
        )
        assert is_placeholder_contact(path) is True

    def test_is_placeholder_false_once_replaced(self, tmp_path: Path) -> None:
        path = _write(
            tmp_path,
            {
                "placeholder_contact_url": "https://example.invalid/x",
                "user_agent_contact_url": "https://a-real-resolving-url.example/contact",
            },
        )
        assert is_placeholder_contact(path) is False


class TestCliMain:
    def test_check_mode_exits_1_and_prints_placeholder(
        self, tmp_path: Path, capsys: pytest.CaptureFixture
    ) -> None:
        path = _write(
            tmp_path,
            {
                "placeholder_contact_url": "https://example.invalid/x",
                "user_agent_contact_url": "https://example.invalid/x",
            },
        )
        exit_code = main([str(path), "--check"])
        out = capsys.readouterr().out
        assert exit_code == 1
        assert out.strip() == "placeholder"

    def test_check_mode_exits_0_and_prints_real(self, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
        path = _write(
            tmp_path,
            {
                "placeholder_contact_url": "https://example.invalid/x",
                "user_agent_contact_url": "https://a-real-resolving-url.example/contact",
            },
        )
        exit_code = main([str(path), "--check"])
        out = capsys.readouterr().out
        assert exit_code == 0
        assert out.strip() == "real"

    def test_no_check_flag_prints_the_url(self, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
        path = _write(
            tmp_path,
            {
                "placeholder_contact_url": "https://example.invalid/x",
                "user_agent_contact_url": "https://a-real-resolving-url.example/contact",
            },
        )
        exit_code = main([str(path)])
        out = capsys.readouterr().out
        assert exit_code == 0
        assert out.strip() == "https://a-real-resolving-url.example/contact"

    def test_invalid_config_exits_1_with_stderr_message(
        self, tmp_path: Path, capsys: pytest.CaptureFixture
    ) -> None:
        path = _write(tmp_path, {"placeholder_contact_url": "https://example.invalid/x"})
        exit_code = main([str(path), "--check"])
        captured = capsys.readouterr()
        assert exit_code == 1
        assert captured.out == ""
        assert "contact_config" in captured.err

    def test_default_with_no_path_uses_the_real_committed_config(
        self, capsys: pytest.CaptureFixture
    ) -> None:
        exit_code = main(["--check"])
        out = capsys.readouterr().out
        # Documents the current known-incomplete state, same as
        # TestLoadRealConfig above -- expected to flip once fixed.
        assert exit_code == 1
        assert out.strip() == "placeholder"
