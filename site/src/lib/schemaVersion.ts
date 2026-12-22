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
//
// Bumped to 6 (2026-12-18): player-metrics and team-summary documents gained
// a top-level data_source field ("live" | "fixtures") driving the "SAMPLE
// DATA" banner -- see SampleDataBanner.astro and docs/ARCHITECTURE.md
// "Site data directory: real vs. sample".
//
// Bumped to 7 (2026-12-18): the career-baseline fetch moved from a broken
// playerId filter to a name-filtered, isAggregate=true shape (see
// docs/DATA-SOURCES.md 1.9.3) that collapses every prior season into one
// row server-side. Two consequences for what this site reads: a career
// baseline's prior_seasons_included is now a [season_lo, season_hi] query
// bound, not an enumerated season list (not read by this site directly,
// but it's where the next field's removal comes from); and
// CareerEntry.prior_seasons_count was removed entirely (types/player.ts) --
// a count derived from that enumerated list no longer means anything once
// the list is just a 2-element bound, so showing it would have been a
// silently wrong number, not a missing one. No template read
// prior_seasons_count, so this is a schema/type change only, not a markup
// change.
//
// Bumped to 8 (2026-12-18): player-metrics documents gained three
// top-level fields -- `last10_totals`/`season_totals_with_team` (plain
// box-score sums over the rolling and season-with-team windows) and
// `last10_games` (one entry per game in that same rolling window) --
// for the new "Last 10 games" box-score table at the top of a player
// page. See types/player.ts's TotalsEntry/GameEntry and
// config/labels.json's `last10_table` display text.
//
// Bumped to 9 (Phase A, point streaks): player-metrics documents gain a
// top-level `streaks` field (types/player.ts's Streaks) and every
// FormEntry (a stat's form.last10/form.season, and headline_form's
// last10/season) gains a `basis` field ("rate" | "streak" | "both" |
// null) -- see metrics/streaks.py and metrics/form.py. team-summary
// documents gain a top-level `active_point_streaks` field
// (types/teamSummary.ts's ActivePointStreakEntry), and each
// form_highlight entry gains `basis`/`streak_games`.
//
// Bumped to 10 (Phase C, PWHL/Detroit Clutch site support): mirrors
// pipeline/wingdex_pipeline/schema_version.py's Phase B bump --
// `form_entry.status`, `style_entry.status`, and `stat_entry.career.status`
// each gain one new enum value, `"not_available_for_league"` (see
// types/player.ts's FormStatus/StyleStatus/CareerStatus and
// lib/format/form.ts, career.ts, style.ts's STATUS_FALLBACK maps). No
// existing field gains a new required key and no NHL document's shape
// changes -- this bump exists only so the site can read the real PWHL
// data/pwhl/players/*.json docs already on disk at schema_version 10,
// not because any NHL document actually changed shape.
//
// Bumped to 11 (Phase C, PWHL gameshifts): mirrors
// pipeline/wingdex_pipeline/schema_version.py's 10 -> 11 bump --
// game_player_stats.schema.json (pipeline-internal, never read by this
// site) gained three provenance fields for the new gameshifts fetch;
// player_metrics.schema.json's own shape did NOT change. The real
// effect on this site is the CAPABILITY MODEL: config/leagues.json's
// single `advanced_metrics` flag was split into `rate_form`/`style`/
// `career` (see types/leagueCapabilities.ts's LeagueCapabilities and
// components/pages/HomePage.astro) -- PWHL now has real per-60 rates,
// rate-based form, and style archetypes (rate_form/style: true), with
// career still false. No FormStatus/StyleStatus/CareerStatus enum
// change (still just reaching "not_available_for_league" from a
// different, finer-grained capability check).
export const SUPPORTED_SCHEMA_VERSION = 11;
