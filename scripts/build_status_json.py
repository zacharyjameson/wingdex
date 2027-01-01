#!/usr/bin/env python3
"""Builds the JSON body for data/last-refresh.json from environment
variables scripts/refresh.sh exports -- kept out of refresh.sh itself
because hand-building correctly-escaped JSON in bash is error-prone.
Pure stdlib (no jsonschema dependency needed here -- this file's shape
is operational status, not part of the pipeline/site data contract),
run via `uv run --project <pipeline dir> python build_status_json.py`
so the same Python/uv toolchain refresh.sh already requires is reused
rather than depending on a separate system `python3`.

Prints the JSON document to stdout; refresh.sh redirects that to
data/last-refresh.json. See docs/OPERATIONS.md "Status file" for the
documented shape.
"""

from __future__ import annotations

import json
import os
import sys


def _bool(name: str) -> bool:
    return os.environ.get(name, "0") in ("1", "true", "True")


def _int_or_none(name: str) -> int | None:
    value = os.environ.get(name, "")
    if value == "" or value == "null":
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _str_or_none(name: str) -> str | None:
    value = os.environ.get(name, "")
    return value if value else None


def _league_block(prefix: str) -> dict:
    return {
        "ran": _bool(f"{prefix}_RAN"),
        "outcome": _str_or_none(f"{prefix}_OUTCOME"),
        "calls_used": _int_or_none(f"{prefix}_CALLS_USED"),
        "max_calls": _int_or_none(f"{prefix}_MAX_CALLS"),
        "games_ingested": _int_or_none(f"{prefix}_GAMES_INGESTED"),
        "games_unavailable": _int_or_none(f"{prefix}_GAMES_UNAVAILABLE"),
        "fail_step": _str_or_none(f"{prefix}_FAIL_STEP"),
        # game-gated-refresh / team-record-reconciliation tasks (2026-12-30):
        "gate": _str_or_none(f"{prefix}_GATE"),  # "light" | "full" | null (didn't run)
        "reconciliation": _str_or_none(f"{prefix}_RECONCILIATION"),  # "ok" | "retried_ok" | "persisted_mismatch" | null
        "shifts_deferred": _int_or_none(f"{prefix}_SHIFTS_DEFERRED"),  # NHL only -- per-run cap, not attempted this run
        "shifts_given_up": _int_or_none(f"{prefix}_SHIFTS_GIVEN_UP"),  # NHL only -- older than max_age_days
        # Adolfsson reconciliation-crash fix (2026-12-30): how many
        # (player, game) appearances were counted with unknown TOI this
        # run (completeness.py's module docstring item 2) -- never
        # fails the run, surfaced here as a count so it's never silent;
        # full per-player/per-game detail is in this run's own log file
        # and the pipeline's --json-summary output, not duplicated here.
        "appearance_unknown_toi_count": _int_or_none(f"{prefix}_APPEARANCE_UNKNOWN_TOI"),
    }


def _canary_league_block(prefix: str) -> dict:
    return {
        "ok": _bool(f"{prefix}_OK"),
        "http_status": _int_or_none(f"{prefix}_HTTP_STATUS"),
        "error": _str_or_none(f"{prefix}_ERROR"),
    }


def main() -> int:
    canary_flag = _bool("REFRESH_CANARY_FLAG")
    doc = {
        "start": _str_or_none("REFRESH_START"),
        "end": _str_or_none("REFRESH_END"),
        "outcome": _str_or_none("REFRESH_OUTCOME"),
        "dry_run": _bool("REFRESH_DRY_RUN_FLAG"),
        "catch_up": _bool("REFRESH_CATCH_UP_FLAG"),
        # Network-canary task (2026-12-30): a `--canary` run makes at most
        # one live call per league and never builds/deploys -- `leagues`/
        # `build`/`swap` below stay in their normal "didn't run" shape
        # (ran: false) for a canary run; this separate `canary` block is
        # the one place its own results live, kept apart from the real
        # `leagues.*` blocks (which describe an actual pipeline `run`,
        # a semantically different thing) rather than overloading them.
        "canary": canary_flag,
        "canary_results": (
            {
                "nhl": _canary_league_block("REFRESH_CANARY_NHL"),
                "pwhl": _canary_league_block("REFRESH_CANARY_PWHL"),
            }
            if canary_flag
            else None
        ),
        "leagues": {
            "nhl": _league_block("REFRESH_NHL"),
            "pwhl": _league_block("REFRESH_PWHL"),
        },
        "build": {
            "ran": _bool("REFRESH_BUILD_RAN"),
            "outcome": _str_or_none("REFRESH_BUILD_OUTCOME"),
            "fail_step": _str_or_none("REFRESH_BUILD_FAIL_STEP"),
        },
        "swap": {
            "outcome": _str_or_none("REFRESH_SWAP_OUTCOME"),
        },
    }
    json.dump(doc, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
