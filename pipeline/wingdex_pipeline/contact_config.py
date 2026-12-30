"""Loads config/contact.json -- the one URL http.py's honest User-Agent
(`USER_AGENT`) advertises as a way to reach the project's operator, per
this pipeline's "be a considerate API citizen" rule. Split out of
http.py itself (User-Agent-contact task, 2026-12-30) for two reasons:

1. Fixing the contact URL is then a one-line data edit (this file), not
   a code change to http.py.
2. scripts/refresh.sh (warn loudly on every live run while it's still a
   placeholder) and scripts/install-launchd.sh (refuse to install while
   it's still a placeholder) can check placeholder status with one tiny
   `uv run python -m wingdex_pipeline.contact_config --check` call each,
   without importing the whole pipeline package or duplicating the
   placeholder's literal value in bash.

**The placeholder is a structural sentinel, not a second hardcoded
literal to keep in sync by hand**: `user_agent_contact_url` counts as
"still a placeholder" exactly when it equals this same file's own
`placeholder_contact_url` field. An owner fixing this only ever needs
to edit `user_agent_contact_url` -- nothing else has to change in
lockstep for the warnings to stop.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import jsonschema

from wingdex_pipeline.io_paths import CONFIG_DIR, CONTACT_CONFIG_PATH

SCHEMA_PATH = CONFIG_DIR / "contact.schema.json"


class ContactConfigError(Exception):
    """Raised for any problem with config/contact.json -- a missing
    file, invalid JSON, or a schema violation. Same fail-closed posture
    as refresh_config.py's RefreshConfigError."""


def load_contact_config(path: Path = CONTACT_CONFIG_PATH) -> dict[str, Any]:
    if not path.exists():
        raise ContactConfigError(f"contact config not found: {path}")
    try:
        with path.open("r", encoding="utf-8") as f:
            config = json.load(f)
    except json.JSONDecodeError as exc:
        raise ContactConfigError(f"{path}: not valid JSON: {exc}") from exc

    with SCHEMA_PATH.open("r", encoding="utf-8") as f:
        schema = json.load(f)
    validator_cls = jsonschema.validators.validator_for(schema)
    validator_cls.check_schema(schema)
    validator = validator_cls(schema)
    errors = sorted(validator.iter_errors(config), key=lambda e: list(e.path))
    if errors:
        details = "\n".join(
            f"  - {'/'.join(str(p) for p in e.path) or '<root>'}: {e.message}" for e in errors
        )
        raise ContactConfigError(f"{path}: {len(errors)} schema validation error(s):\n{details}")
    return config


def contact_url(path: Path = CONTACT_CONFIG_PATH) -> str:
    """The URL to put in the User-Agent header -- real or still a
    placeholder, this function doesn't care which; see
    `is_placeholder_contact` for that question."""
    return load_contact_config(path)["user_agent_contact_url"]


def is_placeholder_contact(path: Path = CONTACT_CONFIG_PATH) -> bool:
    config = load_contact_config(path)
    return config["user_agent_contact_url"] == config["placeholder_contact_url"]


def main(argv: list[str] | None = None) -> int:
    """`python -m wingdex_pipeline.contact_config [<path>] [--check]`.

    `<path>` is optional and defaults to the real committed
    config/contact.json -- scripts/refresh.sh and scripts/install-
    launchd.sh always call this with no path. It exists mainly so this
    CLI entry point itself is testable against a throwaway config
    without monkeypatching a function's already-bound default
    argument (a real Python gotcha: a module-level constant used as a
    default parameter value is bound once, at function-definition
    time -- patching the module attribute afterward doesn't change it).

    No `--check`: prints the resolved contact URL (real or placeholder)
    to stdout, exit 0 -- or prints an error to stderr and exits 1 if
    the config itself is missing/invalid.

    `--check`: prints "placeholder" or "real" to stdout; exit 1 for
    "placeholder", exit 0 for "real" (and exit 1 with a stderr message
    for a missing/invalid config, same as above) -- deliberately a
    plain exit-code signal so scripts/install-launchd.sh's `if ...; then
    refuse` reads naturally, and scripts/refresh.sh's warning-but-never-
    blocking use just ignores the exit code and only reads stdout.
    """
    argv = sys.argv[1:] if argv is None else argv
    check = "--check" in argv
    positional = [a for a in argv if a != "--check"]
    path = Path(positional[0]) if positional else CONTACT_CONFIG_PATH

    try:
        config = load_contact_config(path)
    except ContactConfigError as exc:
        print(f"[contact_config] {exc}", file=sys.stderr)
        return 1

    if check:
        placeholder = config["user_agent_contact_url"] == config["placeholder_contact_url"]
        print("placeholder" if placeholder else "real")
        return 1 if placeholder else 0

    print(config["user_agent_contact_url"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
