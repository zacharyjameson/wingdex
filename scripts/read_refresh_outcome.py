#!/usr/bin/env python3
"""Prints data/last-refresh.json's own "outcome" field to stdout, or
"failed" if the file is missing/unreadable/has no such field. Used by
.github/workflows/nightly.yml's "Read refresh outcome" step -- kept as
its own tiny script rather than an inline Python snippet inside the
workflow's YAML `run:` block, which is fragile to get right (a real,
confirmed bug while building this: an unindented multi-line `python -c`
heredoc-style snippet breaks out of a YAML block scalar's required
indentation and corrupts the whole document's parse -- caught by
pipeline/tests/test_nightly_workflow_lint.py, which parses the real
workflow file with PyYAML).
"""

from __future__ import annotations

import json
import sys


def read_outcome(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        return doc.get("outcome") or "failed"
    except (OSError, json.JSONDecodeError):
        return "failed"


def main() -> int:
    path = sys.argv[1] if len(sys.argv) > 1 else "data/last-refresh.json"
    print(read_outcome(path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
