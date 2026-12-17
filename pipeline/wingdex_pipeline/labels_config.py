"""Loads config/labels.json -- hand-maintained display text for the
form (on_fire/ice_cold) and style (archetype) overlay tags computed in
metrics/form.py and metrics/style.py.

Mirrors league_config.py's load/validate/publish pattern for
config/leagues.json, but kept as a separate file and schema: labels.json
is pure display copy for a cross-cutting feature (form/style tags apply
to both skaters and goalies, across stat categories), not a per-league
capability descriptor. Classification logic (which tag, if any, applies)
lives in metrics/form.py / metrics/style.py and never reads this file --
only the already-decided tag *key* is looked up here, so the label
lookup functions below are pure (take an already-loaded config dict) and
easy to test without touching the filesystem.
"""

from __future__ import annotations

import json
from functools import cache
from typing import Any

from wingdex_pipeline.io_paths import LABELS_CONFIG_PATH, labels_output_path
from wingdex_pipeline.schema_validate import validate_document


@cache
def load_labels_config() -> dict[str, Any]:
    with LABELS_CONFIG_PATH.open("r", encoding="utf-8") as f:
        config = json.load(f)
    validate_document(config, "labels.schema.json")
    return config


def form_label(tag: str | None, labels_config: dict[str, Any], scope: str) -> str | None:
    """Display text for a form tag key ("on_fire"/"ice_cold") at a given
    scope ("last10"/"season" -- see metrics/form.py's SCOPE_LAST10/
    SCOPE_SEASON), or None for no tag. Scoped because the two
    evaluators' wording must name which window they're about (e.g. "On
    fire (last 10)" vs. "Hot season") -- the same tag key means a
    different sentence depending on scope. `labels_config` is an
    already-loaded (and validated) config dict -- pass
    `load_labels_config()` in production, or a small fixture dict in
    tests.
    """
    if tag is None:
        return None
    return labels_config["form"][scope][tag]["label"]


def style_label(archetype: str | None, labels_config: dict[str, Any]) -> str | None:
    """Display text for a style archetype slug, or None for no archetype
    (e.g. a goalie, or a player below the style sample floor)."""
    if archetype is None:
        return None
    return labels_config["style"][archetype]["label"]


def headline_label(stat_key: str, labels_config: dict[str, Any]) -> str:
    """Tooltip-style text naming WHICH stat a player's top-level
    `headline_form` is about (e.g. "Scoring form" for points_per_60,
    "Save percentage form" for save_pct) -- `headline_form` is a copy of
    that stat's own form result, so a UI showing just the badge still
    needs to say what it's a badge of. Unlike `form_label`/`style_label`,
    never None: every role's designated headline stat has an entry here
    by construction (see config/labels.json's `headline` section).
    """
    return labels_config["headline"][stat_key]["label"]


def publish_labels() -> None:
    """Copy config/labels.json (hand-maintained) to data/labels.json
    (pipeline-published) after validating it, same reasoning as
    league_config.publish_league_capabilities: the site only ever reads
    data/, never config/ directly.
    """
    config = load_labels_config()  # already validates
    output_path = labels_output_path()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)
        f.write("\n")
