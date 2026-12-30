"""One-time, in-place migrations for already-written career-baseline
files whose shape fell behind a `CURRENT_SCHEMA_VERSION` bump -- for the
specific case where the new shape can be *reconstructed from data the
old file already has*, with no live refetch at all.

**Why this module exists, and why it is not a general migrations
framework.** `metrics/career.ensure_career_baselines`'s normal staleness
path (`_existing_baseline_if_current`) treats ANY `schema_version`
mismatch as "missing" and schedules a live refetch for that player --
the right default in general, since a shape change can mean the raw
source data needs re-reading too. But some transitions don't need that
-- either because the new field is a pure function of data the old file
already stores (schema_version 4 -> 5, 2026-12-17: four new per-game
skater rate stats, whose numerators are the exact same raw sums their
per-60 counterparts already have), or because `career_baseline.schema.json`
itself didn't change shape at all even though the shared counter moved
for an unrelated reason elsewhere in the contract (schema_version 5 -> 6,
same day: a `data_source` field was added to player/team-summary docs,
which career baselines don't carry and the site never reads them for
anyway).

That distinction matters right now specifically because a live refetch
is NOT merely wasteful here -- it is currently IMPOSSIBLE: the NHL's
playerId-filtered career-history endpoint is confirmed broken against
`--source live` (docs/DATA-SOURCES.md 1.9.3, root cause not yet found).
Forcing a refetch for either transition above would permanently drop a
real player's whole career baseline (not just this season's data) until
NHL fixes their endpoint. This module exists so a schema bump that
doesn't actually need new data from the API never has to make that
trade.

**Chained, one version-step bridge at a time -- not a straight jump to
CURRENT_SCHEMA_VERSION.** Each `_bridge_<N>_to_<N+1>` function below
transforms a document at EXACTLY version N into one at EXACTLY version
N+1, and stamps that literal next version, never
`CURRENT_SCHEMA_VERSION` directly -- if it stamped the live constant, a
future, unrelated bump (say to 7) would make an old v4 file jump straight
to 7 through this one function, silently skipping whatever the 6->7
bridge was supposed to do. `migrate_career_baseline_file` walks the
`BRIDGES` chain one step at a time until it reaches
`CURRENT_SCHEMA_VERSION` (or runs out of known bridges, in which case the
file is left untouched and reported `needs_refetch`).

**Scope, deliberately narrow.** This module is meant to be retired (or
have its oldest bridges deleted) once nothing on disk is ever found below
its lowest known version -- it is not a permanent, indefinitely-growing
archive of every past migration. Each new schema bump that can be
bridged this way adds exactly one new `_bridge_<N>_to_<N+1>` function and
one `BRIDGES` entry, each independently tested.

**No bridge for schema_version 6 -> 7 (2026-12-18), and that is
deliberate, not an oversight.** That bump changed what
`prior_seasons_included` MEANS (see schema_version.py and
career_baseline.schema.json): it used to be the exact list of prior
seasons summed; it is now the `[season_lo, season_hi]` query bound,
because the new name-filtered career fetch (docs/DATA-SOURCES.md 1.9.3)
asks the API to pre-aggregate every matching season server-side and no
longer sees individual seasons at all. An old v6 file's enumerated list
is NOT reconstructable into the new bound's meaning from its own
content (its `min`/`max` season actually played is a different fact
than the fixed query bound `CAREER_SEASON_LO`/`previous_season_id`
would have used) -- bridging it as pure bookkeeping, the way 5 -> 6 was,
would silently leave semantically-wrong data under a schema_version
that claims it's current. Unlike the 2026-12-17 bumps, the live career
endpoint is NOT broken anymore, so there is no cost to simply letting
these files fall through to `needs_refetch` and be rebuilt fresh by
`ensure_career_baselines` -- exactly the intended, no-bridge-needed
outcome this module already supports.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from wingdex_pipeline.io_paths import career_dir
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.schema_version import CURRENT_SCHEMA_VERSION

# A new per-game baseline's numerator is the exact same raw sum as its
# per-60 counterpart -- see module docstring. Mirrors
# metrics/rates.SKATER_RATE_SPECS' per-game/per-60 pairing, but kept as
# its own literal mapping here rather than imported, so this migration's
# behavior is pinned to what schema_version 5 actually needs regardless
# of how rates.py's specs evolve after that.
PER_GAME_FROM_PER_60: dict[str, str] = {
    "points_per_game": "points_per_60",
    "shots_per_game": "shots_per_60",
    "hits_per_game": "hits_per_60",
    "blocked_shots_per_game": "blocked_shots_per_60",
}


@dataclass(frozen=True)
class MigrationOutcome:
    path: Path
    player_id: int
    action: str  # "migrated" | "already_current" | "needs_refetch"
    detail: str


def _baseline_entry_from_sums(numerator_sum: float, denominator_sum: float) -> dict[str, float | None]:
    """Same divide-by-zero guard as metrics.rates.ratio_of_sums: no
    games played at all (a true-rookie, no_prior_seasons baseline) gives
    value=None, not a ZeroDivisionError or a fabricated 0.0.
    """
    value = None if denominator_sum <= 0 else round(numerator_sum / denominator_sum, 3)
    return {"value": value, "numerator_sum": numerator_sum, "denominator_sum": denominator_sum}


def migrate_skater_baseline_v4_to_v5(doc: dict[str, Any]) -> dict[str, Any]:
    """Add the four new per-game baseline entries to a schema_version 4
    skater career-baseline document, landing it at EXACTLY schema_version
    5 (never CURRENT_SCHEMA_VERSION directly -- see module docstring).
    Returns a NEW dict; `doc` itself is never mutated. Raises ValueError
    if `doc` is missing a per-60 baseline this migration needs to derive
    from (should never happen for a genuine schema_version 4 file -- see
    module docstring -- but this is data from disk, not a type-checked
    value, so it's checked rather than assumed).
    """
    if doc["role"] != "skater":
        raise ValueError(
            f"migrate_skater_baseline_v4_to_v5 is only for role='skater' documents, got role={doc['role']!r}"
        )
    old_baselines = doc["baselines"]
    prior_games = doc["prior_games"]
    new_baselines = dict(old_baselines)
    for per_game_key, per_60_key in PER_GAME_FROM_PER_60.items():
        if per_60_key not in old_baselines:
            raise ValueError(
                f"cannot migrate player {doc.get('player_id')}: missing {per_60_key!r} "
                f"baseline to derive {per_game_key!r} from -- not a genuine schema_version "
                "4 skater document"
            )
        numerator_sum = old_baselines[per_60_key]["numerator_sum"]
        new_baselines[per_game_key] = _baseline_entry_from_sums(numerator_sum, prior_games)
    return {**doc, "baselines": new_baselines, "schema_version": 5}


def migrate_goalie_baseline_v4_to_v5(doc: dict[str, Any]) -> dict[str, Any]:
    """Goalie baselines' shape didn't change in this bump (no per-game
    stats were added for goalies -- see metrics/rates.GOALIE_RATE_SPECS).
    This is schema_version bookkeeping only: the document is otherwise
    byte-for-byte the same.
    """
    if doc["role"] != "goalie":
        raise ValueError(
            f"migrate_goalie_baseline_v4_to_v5 is only for role='goalie' documents, got role={doc['role']!r}"
        )
    return {**doc, "schema_version": 5}


def _bridge_4_to_5(doc: dict[str, Any]) -> dict[str, Any]:
    if doc["role"] == "skater":
        return migrate_skater_baseline_v4_to_v5(doc)
    return migrate_goalie_baseline_v4_to_v5(doc)


def migrate_any_role_baseline_v5_to_v6(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 5 -> 6 (2026-12-17): a `data_source` field was
    added to player-metrics and team-summary documents, for the "SAMPLE
    DATA" site banner. `career_baseline.schema.json` itself did not
    change at all -- career baselines are internal pipeline state, never
    read by the site -- so this is pure bookkeeping, identical for both
    roles.
    """
    return {**doc, "schema_version": 6}


def _bridge_5_to_6(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v5_to_v6(doc)


def migrate_any_role_baseline_v8_to_v9(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 8 -> 9 (Phase A, point streaks): a player doc gains
    a top-level `streaks` field and each stat_entry's `form.last10` gains
    a `basis` field (see schema_version.py). Neither touches
    `career_baseline.schema.json` -- streaks are computed purely from
    this season's own per-game rows, never a career baseline, and a
    career baseline file carries no per-stat `form` of its own to gain a
    `basis` on. Pure bookkeeping, identical for both roles, same
    situation the 5 -> 6 bump was in.
    """
    return {**doc, "schema_version": 9}


def _bridge_8_to_9(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v8_to_v9(doc)


def migrate_any_role_baseline_v9_to_v10(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 9 -> 10 (Phase B, PWHL pipeline): three enums on
    `player_metrics.schema.json` (`form_entry.status`, `style_entry.
    status`, `stat_entry.career.status`) gain one new allowed value,
    `"not_available_for_league"` (see schema_version.py). A career
    baseline file carries none of those three fields -- it has no
    `form`/`style` at all, and its own top-level `status` is a different
    enum (`"has_baseline"`/`"no_prior_seasons"`) that didn't change.
    Pure bookkeeping, identical for both roles, same situation the
    5 -> 6 and 8 -> 9 bumps were in.
    """
    return {**doc, "schema_version": 10}


def _bridge_9_to_10(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v9_to_v10(doc)


def migrate_any_role_baseline_v10_to_v11(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 10 -> 11 (Phase C, PWHL gameshifts): three new
    required top-level fields on `game_player_stats.schema.json`
    (`skater_toi_available`/`skater_toi_source_endpoint`/
    `skater_toi_raw_response_hash`) and config/leagues.json's single
    `advanced_metrics` capability splitting into `rate_form`/`style`/
    `career` (see schema_version.py). Neither touches
    `career_baseline.schema.json` -- a career baseline carries no
    per-game TOI provenance fields and no capability flags of its own.
    Pure bookkeeping, identical for both roles, same situation the
    5 -> 6, 8 -> 9, and 9 -> 10 bumps were in. (Per-game document files
    themselves are a SEPARATE concern this module doesn't cover at all
    -- see schema_version.py's note on this bump and ingest.py's
    `enrich_pwhl_games_with_shifts`, which rewrites every PWHL game file
    it touches.)
    """
    return {**doc, "schema_version": 11}


def _bridge_10_to_11(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v10_to_v11(doc)


def migrate_any_role_baseline_v11_to_v12(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 11 -> 12 (styling pass v2, skater-leader floor
    scaling): `team_summary.schema.json` gained a required
    `team_games_played` field (and `min_games_played_for_leaders` now
    means the EFFECTIVE floor, not the raw config echo), and
    `player_metrics.schema.json` had a description-only wording change
    (the last10 form label's site-rendered text dropped its baked-in
    "(last 10)" suffix in favor of the site's own league-aware window
    text). Neither touches `career_baseline.schema.json` -- a career
    baseline carries no leader-floor or form-label-text fields of its
    own. Pure bookkeeping, identical for both roles, same situation the
    5 -> 6, 8 -> 9, 9 -> 10, and 10 -> 11 bumps were in. See
    schema_version.py's own note on this bump.
    """
    return {**doc, "schema_version": 12}


def _bridge_11_to_12(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v11_to_v12(doc)


def migrate_any_role_baseline_v12_to_v13(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 12 -> 13 (early-read percentiles via shrinkage,
    2026-12-22): `player_metrics.schema.json` gained a required
    top-level `confidence` field and a required `confidence_tier` field
    on `stat_entry`/`style_entry`, and `team_summary.schema.json`'s
    `leaders.save_pct` changed from an object to a plain array with new
    `gaa`/`confidence_tier` fields on each entry. Neither touches
    `career_baseline.schema.json` -- a career baseline carries no
    confidence tier or goalie-leader fields of its own. Pure
    bookkeeping, identical for both roles, same situation the
    5 -> 6, 8 -> 9, 9 -> 10, 10 -> 11, and 11 -> 12 bumps were in. See
    schema_version.py's own note on this bump.
    """
    return {**doc, "schema_version": 13}


def _bridge_12_to_13(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v12_to_v13(doc)


def migrate_any_role_baseline_v13_to_v14(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 13 -> 14 (shot-location zones, 2026-12-22):
    `player_metrics.schema.json` gained a required top-level
    `shot_zones` field. Doesn't touch `career_baseline.schema.json` --
    a career baseline carries no per-game shot events or zone data at
    all. Pure bookkeeping, identical for both roles, same situation
    every earlier pure-bookkeeping bump was in. See schema_version.py's
    own note on this bump.
    """
    return {**doc, "schema_version": 14}


def _bridge_13_to_14(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v13_to_v14(doc)


def migrate_any_role_baseline_v14_to_v15(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 14 -> 15 (Phase 3, linemates/lines, 2026-12-22):
    `player_metrics.schema.json` gained a required top-level
    `deployment` field and `team_summary.schema.json` gained a
    required top-level `lines` field (role/linemates/TOI split and
    team line clustering, both built from real shift documents -- see
    metrics/lines.py). Doesn't touch `career_baseline.schema.json` -- a
    career baseline carries no shift-based deployment data of any
    kind. Pure bookkeeping, identical for both roles, same situation
    every earlier pure-bookkeeping bump was in. See schema_version.py's
    own note on this bump.
    """
    return {**doc, "schema_version": 15}


def _bridge_14_to_15(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v14_to_v15(doc)


def migrate_any_role_baseline_v15_to_v16(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 15 -> 16 (forward-trio effectiveness, 2026-12-23):
    `team_summary.schema.json` gained a required top-level
    `line_effectiveness` field, and `player_metrics.schema.json`'s
    `deployment` field (+ `team_summary.schema.json`'s `lines` field)
    gained `latest_game_date` plus a `since_date` on each scope -- see
    metrics/line_effectiveness.py and schema_version.py's own note on
    this bump. Doesn't touch `career_baseline.schema.json` -- a career
    baseline carries no shot-attempt or deployment-scope data of any
    kind. Pure bookkeeping, identical for both roles, same situation
    every earlier pure-bookkeeping bump was in.
    """
    return {**doc, "schema_version": 16}


def _bridge_15_to_16(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v15_to_v16(doc)


def migrate_any_role_baseline_v16_to_v17(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 16 -> 17 (PWHL shot events, Phase 1+2, 2026-12-23):
    `ShotEvent`/`GameShotsDocument` gained new fields (nullable
    x_norm/y_norm/zone, `shot_quality`, scorer-on-ice provenance) and
    `player_metrics.schema.json` gained a required top-level
    `shot_summary` field -- see schema_version.py's own note on this
    bump. Doesn't touch `career_baseline.schema.json` -- a career
    baseline carries no shot-event or shot-summary data of any kind.
    Pure bookkeeping, identical for both roles, same situation every
    earlier pure-bookkeeping bump was in.
    """
    return {**doc, "schema_version": 17}


def _bridge_16_to_17(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v16_to_v17(doc)


def migrate_any_role_baseline_v17_to_v18(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 17 -> 18 (orientation-derivation + jersey-number
    task, 2026-12-23): `player_metrics.schema.json`'s `shot_zones`
    object gained `shots_placed`/`shots_unoriented`, and its top level
    gained a required `jersey_number` field -- see schema_version.py's
    own note on this bump. Doesn't touch `career_baseline.schema.json`
    -- a career baseline carries no shot-zone or jersey-number data of
    any kind. Pure bookkeeping, identical for both roles, same
    situation every earlier pure-bookkeeping bump was in.
    """
    return {**doc, "schema_version": 18}


def _bridge_17_to_18(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v17_to_v18(doc)


def migrate_any_role_baseline_v18_to_v19(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 18 -> 19 (real-rink-graphic + CSS-only shot-
    filters task, 2026-12-23): `player_metrics.schema.json`'s
    `shot_zones.shots[]` item gained a required `strength_state` field,
    and a goalie's `shot_zones` now also populates `shots[]` (shots he
    faced) -- see schema_version.py's own note on this bump. Doesn't
    touch `career_baseline.schema.json` -- a career baseline carries no
    shot-event data of any kind. Pure bookkeeping, identical for both
    roles, same situation every earlier pure-bookkeeping bump was in.
    """
    return {**doc, "schema_version": 19}


def _bridge_18_to_19(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v18_to_v19(doc)


def migrate_any_role_baseline_v19_to_v20(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 19 -> 20 (player-page rebalance task, 2026-12-23):
    `player_metrics.schema.json` gained a new required top-level
    `season_games` array (the player's full-season game-by-game log,
    unsliced -- see schema_version.py's own note on this bump). Doesn't
    touch `career_baseline.schema.json` -- a career baseline carries no
    per-game log of any kind, `last10_games` included. Pure bookkeeping,
    identical for both roles, same situation every earlier pure-
    bookkeeping bump was in.
    """
    return {**doc, "schema_version": 20}


def _bridge_19_to_20(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v19_to_v20(doc)


def migrate_any_role_baseline_v20_to_v21(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 20 -> 21 (bio task, 2026-12-23):
    `player_metrics.schema.json` gained three new required top-level
    fields -- `height_in`/`weight_lb`/`shoots_catches` -- see
    schema_version.py's own note on this bump. Doesn't touch
    `career_baseline.schema.json` -- a career baseline carries no bio
    data of any kind. Pure bookkeeping, identical for both roles, same
    situation every earlier pure-bookkeeping bump was in.
    """
    return {**doc, "schema_version": 21}


def _bridge_20_to_21(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v20_to_v21(doc)


def migrate_any_role_baseline_v21_to_v22(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 21 -> 22 (deployment-card new-insights task,
    2026-12-23): each `player_metrics.schema.json` `deployment_scope`
    gained `special_teams_rank`/`shift_length_vs_group`/`impact` -- see
    schema_version.py's own note on this bump. Doesn't touch
    `career_baseline.schema.json` -- a career baseline has no
    deployment concept at all. Pure bookkeeping, identical for both
    roles, same situation every earlier pure-bookkeeping bump was in.
    """
    return {**doc, "schema_version": 22}


def _bridge_21_to_22(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v21_to_v22(doc)


def migrate_any_role_baseline_v22_to_v23(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 22 -> 23 (PWHL points-rule bug fix, 2026-12-30):
    `team_record.schema.json` gained `excluded_games` (top-level),
    `ot_wins` (`team_standings_row`), and `tie_note` (`rank_of`) -- see
    schema_version.py's own note on this bump. Doesn't touch
    `career_baseline.schema.json` -- a career baseline has no standings
    concept at all. Pure bookkeeping, identical for both roles, same
    situation every earlier pure-bookkeeping bump was in.
    """
    return {**doc, "schema_version": 23}


def _bridge_22_to_23(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v22_to_v23(doc)


def migrate_any_role_baseline_v23_to_v24(doc: dict[str, Any]) -> dict[str, Any]:
    """schema_version 23 -> 24 (Adolfsson reconciliation-crash fix,
    2026-12-30): `player_metrics.schema.json`'s `game_entry` $def gained
    a required `toi_unavailable_reason` field -- see schema_version.py's
    own note on this bump. Doesn't touch `career_baseline.schema.json`
    -- a career baseline has no `game_entry` rows at all. Pure
    bookkeeping, identical for both roles, same situation every earlier
    pure-bookkeeping bump was in.
    """
    return {**doc, "schema_version": 24}


def _bridge_23_to_24(doc: dict[str, Any]) -> dict[str, Any]:
    return migrate_any_role_baseline_v23_to_v24(doc)


# One entry per known, bridgeable (version N) -> (version N+1) step, each
# independently tested -- see module docstring. Ordered oldest-first for
# readability; `migrate_career_baseline_file` looks these up by key, not
# by position. No entries for 6->7 or 7->8 (deliberate -- see module
# docstring: those transitions changed what a field MEANS, not just
# whether it's present, so there's no pure-bookkeeping bridge for them).
BRIDGES: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {
    4: _bridge_4_to_5,
    5: _bridge_5_to_6,
    8: _bridge_8_to_9,
    9: _bridge_9_to_10,
    10: _bridge_10_to_11,
    11: _bridge_11_to_12,
    12: _bridge_12_to_13,
    13: _bridge_13_to_14,
    14: _bridge_14_to_15,
    15: _bridge_15_to_16,
    16: _bridge_16_to_17,
    17: _bridge_17_to_18,
    18: _bridge_18_to_19,
    19: _bridge_19_to_20,
    20: _bridge_20_to_21,
    21: _bridge_21_to_22,
    22: _bridge_22_to_23,
    23: _bridge_23_to_24,
}


def migrate_career_baseline_file(doc: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Decide what to do with one already-loaded career-baseline
    document. Returns `(migrated_doc, "migrated")` (caller should
    validate and write it), `(None, "already_current")` (nothing to do),
    or `(None, "needs_refetch")` (this file's schema_version has no
    complete chain of known bridges up to CURRENT_SCHEMA_VERSION -- leave
    it for `ensure_career_baselines`'s normal live-refetch staleness
    path). A document is never returned partially migrated: if the chain
    runs out before reaching CURRENT_SCHEMA_VERSION, nothing is applied
    at all and the ORIGINAL document's version is what gets reported.
    """
    version = doc.get("schema_version")
    if version == CURRENT_SCHEMA_VERSION:
        return None, "already_current"

    migrated = doc
    while migrated.get("schema_version") in BRIDGES:
        if migrated["schema_version"] == CURRENT_SCHEMA_VERSION:
            break
        bridge = BRIDGES[migrated["schema_version"]]
        migrated = bridge(migrated)

    if migrated.get("schema_version") != CURRENT_SCHEMA_VERSION:
        return None, "needs_refetch"
    return migrated, "migrated"


def migrate_career_baselines_on_disk(
    league: str, season: str, *, dry_run: bool = False
) -> list[MigrationOutcome]:
    """Walk every file under `data/<league>/career/<season>/`, migrating
    each bridgeable file in place (validated against the current schema
    before being written) and leaving every other file untouched.
    Idempotent: a second run finds everything already at
    CURRENT_SCHEMA_VERSION and migrates nothing. `dry_run=True` reports
    what WOULD happen without writing anything -- useful to run once by
    hand before trusting this against the real data/ tree.
    """
    directory = career_dir(league, season)
    outcomes: list[MigrationOutcome] = []
    if not directory.exists():
        return outcomes

    for path in sorted(directory.glob("*.json")):
        with path.open("r", encoding="utf-8") as f:
            doc = json.load(f)
        original_version = doc.get("schema_version")
        migrated, action = migrate_career_baseline_file(doc)

        if action == "migrated":
            assert migrated is not None  # for type checkers; guaranteed by the action
            validate_document(migrated, "career_baseline.schema.json")
            if not dry_run:
                with path.open("w", encoding="utf-8") as f:
                    json.dump(migrated, f, indent=2)
                    f.write("\n")
            outcomes.append(
                MigrationOutcome(
                    path=path,
                    player_id=doc["player_id"],
                    action="migrated",
                    detail=f"schema_version {original_version} -> {CURRENT_SCHEMA_VERSION}"
                    + (" (dry run, not written)" if dry_run else ""),
                )
            )
        elif action == "already_current":
            outcomes.append(
                MigrationOutcome(
                    path=path,
                    player_id=doc["player_id"],
                    action="already_current",
                    detail=f"already at schema_version {CURRENT_SCHEMA_VERSION}, no change needed",
                )
            )
        else:
            outcomes.append(
                MigrationOutcome(
                    path=path,
                    player_id=doc["player_id"],
                    action="needs_refetch",
                    detail=(
                        f"schema_version {original_version!r} has no complete migration chain "
                        "to the current schema -- will be refetched by ensure_career_baselines "
                        "the next time this player has no other usable baseline"
                    ),
                )
            )
    return outcomes
