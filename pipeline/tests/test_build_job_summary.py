"""Offline tests for scripts/build_job_summary.py (the GitHub Actions job
summary builder) -- imported directly by path since scripts/ isn't a
package, mirroring how test_refresh.sh exercises build_status_json.py
via subprocess instead. Here we import it as a module for speed/clarity
since there's real branching logic worth unit testing directly.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "build_job_summary.py"
_spec = importlib.util.spec_from_file_location("build_job_summary", SCRIPT_PATH)
assert _spec is not None and _spec.loader is not None
build_job_summary = importlib.util.module_from_spec(_spec)
sys.modules["build_job_summary"] = build_job_summary
_spec.loader.exec_module(build_job_summary)


class TestCanarySummary:
    def test_canary_ok(self) -> None:
        doc = {
            "outcome": "ok",
            "canary": True,
            "canary_results": {
                "nhl": {"ok": True, "http_status": 200, "error": None},
                "pwhl": {"ok": True, "http_status": 200, "error": None},
            },
        }
        out = build_job_summary.build_summary(doc)
        assert "outcome: `ok`" in out
        assert "Canary run" in out
        assert "nhl" in out and "http_status=200" in out

    def test_canary_blocked(self) -> None:
        doc = {
            "outcome": "failed",
            "canary": True,
            "canary_results": {"nhl": {"ok": False, "http_status": 403, "error": "403 from x"}},
        }
        out = build_job_summary.build_summary(doc)
        assert "outcome: `failed`" in out
        assert "http_status=403" in out


class TestNormalRunSummary:
    def test_ok_run(self) -> None:
        doc = {
            "outcome": "ok",
            "canary": False,
            "leagues": {
                "nhl": {
                    "ran": True,
                    "outcome": "ok",
                    "calls_used": 31,
                    "max_calls": 70,
                    "games_ingested": 1,
                    "gate": "full",
                    "reconciliation": "ok",
                },
                "pwhl": {"ran": False},
            },
            "build": {"outcome": "ok"},
            "swap": {"outcome": "ok"},
        }
        out = build_job_summary.build_summary(doc)
        assert "nhl" in out
        assert "calls 31/70" in out
        assert "pwhl" not in out  # didn't run, not mentioned
        assert "**build**: `ok`" in out

    def test_partial_run_adds_explanatory_note(self) -> None:
        doc = {
            "outcome": "partial",
            "canary": False,
            "leagues": {
                "nhl": {
                    "ran": True,
                    "outcome": "partial",
                    "calls_used": 5,
                    "max_calls": 70,
                    "games_ingested": 0,
                    "gate": "light",
                    "reconciliation": "persisted_mismatch",
                },
                "pwhl": {"ran": False},
            },
            "build": {"outcome": "ok"},
            "swap": {"outcome": "ok"},
        }
        out = build_job_summary.build_summary(doc)
        assert "Partial run" in out

    def test_no_league_ran(self) -> None:
        doc = {
            "outcome": "ok",
            "canary": False,
            "leagues": {"nhl": {"ran": False}, "pwhl": {"ran": False}},
            "build": {"outcome": "skipped"},
            "swap": {"outcome": "skipped"},
        }
        out = build_job_summary.build_summary(doc)
        assert "no league was requested" in out


class TestMainEntrypoint:
    def test_missing_file_does_not_raise(self, tmp_path: Path) -> None:
        missing = tmp_path / "nope.json"
        sys.argv = ["build_job_summary.py", str(missing)]
        rc = build_job_summary.main()
        assert rc == 0

    def test_reads_real_file(self, tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
        import json

        p = tmp_path / "last-refresh.json"
        p.write_text(json.dumps({"outcome": "ok", "canary": False, "leagues": {}, "build": {}, "swap": {}}))
        sys.argv = ["build_job_summary.py", str(p)]
        rc = build_job_summary.main()
        assert rc == 0
        out = capsys.readouterr().out
        assert "outcome: `ok`" in out
