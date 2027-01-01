"""Offline tests for scripts/read_refresh_outcome.py -- see that file's
own docstring for why this is a standalone script rather than an inline
python -c snippet in the workflow YAML (a real bug caught while building
this: an unindented multi-line snippet breaks a YAML block scalar).
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "read_refresh_outcome.py"
_spec = importlib.util.spec_from_file_location("read_refresh_outcome", SCRIPT_PATH)
assert _spec is not None and _spec.loader is not None
read_refresh_outcome = importlib.util.module_from_spec(_spec)
sys.modules["read_refresh_outcome"] = read_refresh_outcome
_spec.loader.exec_module(read_refresh_outcome)


class TestReadOutcome:
    def test_reads_real_outcome(self, tmp_path: Path) -> None:
        p = tmp_path / "status.json"
        p.write_text(json.dumps({"outcome": "partial"}))
        assert read_refresh_outcome.read_outcome(str(p)) == "partial"

    def test_missing_file_is_failed(self, tmp_path: Path) -> None:
        assert read_refresh_outcome.read_outcome(str(tmp_path / "nope.json")) == "failed"

    def test_invalid_json_is_failed(self, tmp_path: Path) -> None:
        p = tmp_path / "status.json"
        p.write_text("not json")
        assert read_refresh_outcome.read_outcome(str(p)) == "failed"

    def test_missing_outcome_field_is_failed(self, tmp_path: Path) -> None:
        p = tmp_path / "status.json"
        p.write_text(json.dumps({"something_else": True}))
        assert read_refresh_outcome.read_outcome(str(p)) == "failed"

    def test_null_outcome_field_is_failed(self, tmp_path: Path) -> None:
        p = tmp_path / "status.json"
        p.write_text(json.dumps({"outcome": None}))
        assert read_refresh_outcome.read_outcome(str(p)) == "failed"
