// The site's own copy of "what schema_version do we know how to render."
//
// Source of truth for the NUMBER is pipeline/wingdex_pipeline/schema_version.py
// (CURRENT_SCHEMA_VERSION) -- the site can't import Python, so this constant
// has to be kept in sync by hand whenever that file's version bumps and the
// shape change affects a field this site reads. Keeping it as one named
// constant (not a magic number inline) means a future bump is a one-line
// diff with a clear blast radius, and every player doc AND the team summary
// doc's schema_version is checked against it at build time (see
// loadPlayers.ts / loadTeamSummary.ts) -- a mismatch fails the build with a
// specific message instead of a vague "undefined is not an object"
// somewhere in a template.
//
// Renamed from SUPPORTED_PLAYER_SCHEMA_VERSION (2026-12-17, team_summary.json
// added) since this is one shared counter for the whole pipeline contract,
// not just player docs -- see schema_version.py's own docstring.
export const SUPPORTED_SCHEMA_VERSION = 5;
