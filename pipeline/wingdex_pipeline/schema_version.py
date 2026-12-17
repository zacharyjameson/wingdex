"""A single shared version number for this pipeline's derived-data shape
contract (every document type under data/<league>/**).

This is one counter for the whole contract, not a separate one per file
type -- the real thing it guards against is a document that's REUSED
across runs within a season (right now, only career baselines --
metrics/career.ensure_career_baselines treats an existing on-disk file
as already up to date and never re-reads its shape) silently staying in
an old, incompatible shape after the code that reads it has moved on.
Peer tables and player-metrics docs are fully rewritten every run
regardless, so for them this field is "for the record," not a staleness
guard -- but it's one field, so every writer carries it for consistency.

Bump this whenever ANY derived document's shape changes in a way that
would make an old on-disk file wrong to reuse as-is. Real example this
was introduced for (2026-12-17): the combined `hits_blocks_per_60`
skater activity stat was split into two separately-ranked stats,
`hits_per_60` and `blocked_shots_per_60` -- an existing career baseline
file written before that change has `baselines` keyed the old way, and
`ensure_career_baselines` must treat it as stale (refetch) rather than
silently serving a document that doesn't have the keys current code
expects.

Bumped again the same day: each stat's `form` field became
`{last10, season}` (two independent evaluators instead of one), and
`style`'s `axes` went from `{offense, physical, shotblock}` (offense an
average of two stats) to `{offense, shots, hits, blocks}` (four
separate percentiles, offense now points_per_60 alone) with three new
archetypes (`offensive_black_hole`, `defensive_black_hole`,
`cardio_merchant`) and new `relative_plus_minus_per_60`/
`toi_percentile` fields, plus a new top-level `headline_form`. Neither
affects career_baseline.schema.json's own shape, but
CURRENT_SCHEMA_VERSION is one shared counter for the whole contract
(see above), so it moves anyway.

Bumped once more the same day: top-level `headline_form` gained
`stat_key`/`stat_label` (a tooltip naming which stat the badge is about
-- "Scoring form"/"Save percentage form" -- since it's otherwise just a
bare copy of one stat's `form` with no indication of which stat).
"""

from __future__ import annotations

CURRENT_SCHEMA_VERSION = 4
