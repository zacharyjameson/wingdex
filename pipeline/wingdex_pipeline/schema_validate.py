"""Thin wrapper around jsonschema so every derived file is validated the
same way, both when the pipeline writes it and (via the exact same schema
files) whenever the site or a test wants to check a document.

This is the literal implementation of the brief's "validate the files
against a schema in both directions" rule: the schema lives once, in
data/schema/*.schema.json, and both ends point at the same file.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

import jsonschema

from wingdex_pipeline.io_paths import SCHEMA_DIR


class SchemaValidationError(Exception):
    """Raised when a derived document fails validation against its schema.

    The pipeline treats this as fatal and refuses to write the file --
    a bad/changed API response should never make it into committed data.
    """


@cache
def _load_schema(schema_filename: str) -> dict[str, Any]:
    path = SCHEMA_DIR / schema_filename
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def validate_document(instance: dict[str, Any], schema_filename: str) -> None:
    """Validate `instance` against data/schema/{schema_filename}.

    Raises SchemaValidationError with every problem found (not just the
    first) so a failure is diagnosable from the error message alone.
    """
    schema = _load_schema(schema_filename)
    validator_cls = jsonschema.validators.validator_for(schema)
    validator_cls.check_schema(schema)
    validator = validator_cls(schema)
    errors = sorted(validator.iter_errors(instance), key=lambda e: list(e.path))
    if errors:
        details = "\n".join(
            f"  - {'/'.join(str(p) for p in e.path) or '<root>'}: {e.message}"
            for e in errors
        )
        raise SchemaValidationError(
            f"{schema_filename}: {len(errors)} validation error(s):\n{details}"
        )


def validate_file(path: Path, schema_filename: str) -> None:
    with path.open("r", encoding="utf-8") as f:
        instance = json.load(f)
    validate_document(instance, schema_filename)
