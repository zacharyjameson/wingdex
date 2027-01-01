#!/usr/bin/env python3
"""Builds a short markdown job summary from data/last-refresh.json, for
`.github/workflows/nightly.yml` to append to $GITHUB_STEP_SUMMARY. Kept
as its own small, testable script rather than inline Python in the
workflow YAML (same reasoning as scripts/build_status_json.py). Pure
stdlib; reads a path given as argv[1] (default: data/last-refresh.json),
prints markdown to stdout, never raises -- a missing/unreadable status
file just produces a short "couldn't read it" summary instead of failing
the whole job over a summary cosmetic.
"""

from __future__ import annotations

import json
import sys


def _league_line(name: str, block: dict) -> str | None:
    if not block.get("ran"):
        return None
    return (
        f"- **{name}**: `{block.get('outcome')}` -- calls "
        f"{block.get('calls_used')}/{block.get('max_calls')}, "
        f"games ingested {block.get('games_ingested')}, "
        f"gate={block.get('gate')}, reconciliation={block.get('reconciliation')}"
    )


def _canary_line(name: str, block: dict) -> str:
    return (
        f"- **{name}**: ok={block.get('ok')} "
        f"http_status={block.get('http_status')} error={block.get('error')}"
    )


def build_summary(doc: dict) -> str:
    lines: list[str] = []
    outcome = doc.get("outcome")
    lines.append(f"### wingdex refresh -- outcome: `{outcome}`")
    lines.append("")

    if doc.get("canary"):
        lines.append("Canary run (reachability probe only -- no data write, build, or deploy).")
        for league, block in (doc.get("canary_results") or {}).items():
            lines.append(_canary_line(league, block))
        return "\n".join(lines) + "\n"

    any_league = False
    for league, block in (doc.get("leagues") or {}).items():
        line = _league_line(league, block)
        if line:
            lines.append(line)
            any_league = True
    if not any_league:
        lines.append("- (no league was requested/ran this run)")

    build = doc.get("build") or {}
    swap = doc.get("swap") or {}
    lines.append(f"- **build**: `{build.get('outcome')}` / **swap**: `{swap.get('outcome')}`")

    if outcome == "partial":
        lines.append("")
        lines.append(
            "Partial run -- at least one league or the build/swap step did not "
            "fully succeed; see the fields above (and the run's own log) for which."
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    path = sys.argv[1] if len(sys.argv) > 1 else "data/last-refresh.json"
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"### wingdex refresh\n\nCould not read `{path}`: {exc}\n")
        return 0
    print(build_summary(doc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
