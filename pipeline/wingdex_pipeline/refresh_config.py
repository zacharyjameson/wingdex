"""Loads and validates config/refresh.json -- scripts/refresh.sh's own
operational config (per-league live-call caps, the minimum interval
between live refreshes, and log retention). This is deliberately NOT
part of the pipeline/site data contract in data/schema/ -- it configures
the automation wrapper around the pipeline, not a document the pipeline
writes or the site reads.

Two ways to use this module:

- From Python (tests, or a future caller): `load_refresh_config(path)`
  returns the parsed+validated dict, or raises `RefreshConfigError`.
- From scripts/refresh.sh: `python -m wingdex_pipeline.refresh_config
  <path-to-refresh.json> --shell` prints the resolved values as
  `KEY=VALUE` shell-sourceable lines (each value safely quoted), or
  prints an error to stderr and exits 1 on an invalid file -- refresh.sh
  fails closed on that exit code before doing anything else, including
  before acquiring its own lock.
"""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path
from typing import Any

import jsonschema

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "config" / "refresh.schema.json"


class RefreshConfigError(Exception):
    """Raised for any problem with config/refresh.json -- a missing file,
    invalid JSON, a schema violation, or a semantic problem the schema
    alone can't express (e.g. catchup_max_calls < normal_max_calls).
    refresh.sh treats this as fail-closed: an invalid config aborts the
    whole run before any live call, build, or lock is attempted.
    """


def _load_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def load_refresh_config(path: Path) -> dict[str, Any]:
    """Parse and validate `path` against config/refresh.schema.json, plus
    one cross-field check the schema itself can't express: every league's
    catchup_max_calls must be >= its normal_max_calls (a --catch-up run
    is meant to allow MORE calls than a normal night, never fewer).
    """
    if not path.exists():
        raise RefreshConfigError(f"refresh config not found: {path}")
    try:
        with path.open("r", encoding="utf-8") as f:
            config = json.load(f)
    except json.JSONDecodeError as exc:
        raise RefreshConfigError(f"{path}: not valid JSON: {exc}") from exc

    schema = _load_schema()
    validator_cls = jsonschema.validators.validator_for(schema)
    validator_cls.check_schema(schema)
    validator = validator_cls(schema)
    errors = sorted(validator.iter_errors(config), key=lambda e: list(e.path))
    if errors:
        details = "\n".join(
            f"  - {'/'.join(str(p) for p in e.path) or '<root>'}: {e.message}" for e in errors
        )
        raise RefreshConfigError(f"{path}: {len(errors)} schema validation error(s):\n{details}")

    for league_name, league_cfg in config["leagues"].items():
        if league_cfg["catchup_max_calls"] < league_cfg["normal_max_calls"]:
            raise RefreshConfigError(
                f"{path}: leagues.{league_name}.catchup_max_calls "
                f"({league_cfg['catchup_max_calls']}) is less than its own "
                f"normal_max_calls ({league_cfg['normal_max_calls']}) -- a catch-up run "
                "must allow at least as many calls as a normal one."
            )

    return config


def _shell_quote(value: Any) -> str:
    return shlex.quote(str(value))


def as_shell_assignments(config: dict[str, Any]) -> str:
    """Render `config` as a block of `KEY=VALUE` lines safe to `source` in
    bash -- see module docstring. League names are upper-cased into the
    variable names (`REFRESH_NHL_TEAM`, `REFRESH_PWHL_NORMAL_MAX_CALLS`,
    etc.) so refresh.sh never has to parse JSON itself.
    """
    lines = [
        f"REFRESH_MIN_HOURS={_shell_quote(config['min_hours_between_refreshes'])}",
        f"REFRESH_LOG_RETENTION_DAYS={_shell_quote(config['log_retention_days'])}",
        f"REFRESH_LEAGUES={_shell_quote(' '.join(sorted(config['leagues'])))}",
        # scripts/install-launchd.sh's own consumer, NOT refresh.sh itself
        # (which has no notion of "which slot triggered me" -- see
        # config/refresh.schema.json's own description on scheduled_times
        # and docs/OPERATIONS.md "Game-gated refresh"/"Scheduling").
        # Defaults to the single 04:30 slot when the key is absent from an
        # older config that predates this field.
        f"REFRESH_SCHEDULED_TIMES={_shell_quote(' '.join(config.get('scheduled_times', ['04:30'])))}",
        # Gate-semantics task (2026-12-30): shared across both leagues
        # (not a per-league block like shift_retry, since peer-table
        # staleness is the same concept for either league) -- see
        # config/refresh.schema.json's own description. Empty string
        # when absent from an older config that predates this field;
        # refresh.sh only passes the --max-days-since-full-refresh flag
        # when this is non-empty.
        f"REFRESH_MAX_DAYS_SINCE_FULL_REFRESH={_shell_quote(config.get('max_days_since_full_refresh', ''))}",
    ]
    for league_name, league_cfg in config["leagues"].items():
        prefix = f"REFRESH_{league_name.upper()}"
        lines.append(f"{prefix}_TEAM={_shell_quote(league_cfg['team'])}")
        lines.append(f"{prefix}_NORMAL_MAX_CALLS={_shell_quote(league_cfg['normal_max_calls'])}")
        lines.append(f"{prefix}_CATCHUP_MAX_CALLS={_shell_quote(league_cfg['catchup_max_calls'])}")
        shift_retry = league_cfg.get("shift_retry")
        max_games = shift_retry["max_games_per_run"] if shift_retry else ""
        max_age_days = shift_retry["max_age_days"] if shift_retry else ""
        lines.append(f"{prefix}_SHIFT_RETRY_MAX_GAMES={_shell_quote(max_games)}")
        lines.append(f"{prefix}_SHIFT_RETRY_MAX_AGE_DAYS={_shell_quote(max_age_days)}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        print(
            "usage: python -m wingdex_pipeline.refresh_config <path-to-refresh.json> [--shell]",
            file=sys.stderr,
        )
        return 1 if not argv else 0

    path = Path(argv[0])
    as_shell = "--shell" in argv[1:]
    try:
        config = load_refresh_config(path)
    except RefreshConfigError as exc:
        print(f"[refresh_config] {exc}", file=sys.stderr)
        return 1

    if as_shell:
        sys.stdout.write(as_shell_assignments(config))
    else:
        print(json.dumps(config, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
