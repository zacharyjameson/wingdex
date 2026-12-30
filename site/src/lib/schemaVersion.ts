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
//
// Bumped to 12 (styling pass v2, skater-leader floor scaling): mirrors
// pipeline/wingdex_pipeline/schema_version.py's 11 -> 12 bump --
// team_summary.schema.json gains a new required top-level field,
// `team_games_played` (types/teamSummary.ts), and
// `min_games_played_for_leaders` now carries the EFFECTIVE floor
// actually applied (scaled down early in a season) rather than always
// echoing config/leagues.json's raw number -- see
// metrics/team_summary.py's module docstring. player_metrics.schema.json
// does not change shape for this bump.
//
// Bumped to 13 (early-read percentiles via statistical shrinkage,
// 2026-12-22): mirrors pipeline/wingdex_pipeline/schema_version.py's
// 12 -> 13 bump -- player_metrics.schema.json gains a required
// top-level `confidence` field (types/player.ts's Confidence) and a
// required `confidence_tier` field on both StatEntry and StyleEntry
// (types/player.ts's ConfidenceTier); StatStatus gains one new value,
// "early_read". team_summary.schema.json's `leaders.save_pct` changes
// from an object (`{min_shots_against, entries}`) to a plain
// GoalieLeaderEntry[] (types/teamSummary.ts), which itself gains
// `gaa`/`confidence_tier` -- the old shots-against floor no longer
// hides a low-sample goalie from that list. See
// lib/format/confidenceTier.ts for the new display helpers and
// config/labels.json's `confidence` block for the badge text.
//
// Bumped to 14 (shot-location zones, 2026-12-22): mirrors
// pipeline/wingdex_pipeline/schema_version.py's 13 -> 14 bump --
// player_metrics.schema.json gains a required top-level `shot_zones`
// field (types/player.ts's ShotZones) -- for a skater, a per-zone
// shots/goals/shooting_pct/share_of_shots breakdown plus a shot-type
// split; for a goalie, a per-zone shots-faced/goals-against/save_pct
// breakdown plus the noise-gated "most goals allowed from X" insight
// (a zone key and the numbers behind it, not a pre-written sentence --
// the site composes the sentence from config/labels.json's `shot_zones`
// info block plus the zone's own `label`, read from
// data/league_capabilities.json's per-league `shot_zones.zones`, same
// pattern every other config-driven label already uses). `status` is
// `"not_available_for_league"` (capabilities.shot_location false),
// `"no_shots_recorded"` (true, but nothing ingested yet for this
// team/player -- PWHL, this round), or `"ok"`.
//
// Bumped to 15 (Phase 3, linemates/lines, 2026-12-22): mirrors
// pipeline/wingdex_pipeline/schema_version.py's 14 -> 15 bump --
// player_metrics.schema.json gains a required top-level `deployment`
// field (types/player.ts's Deployment: role, top-3 5v5 linemates, PP
// unit, best PK partner, TOI split by strength state, season +
// conditional last_n scopes) and team_summary.schema.json gains a
// required top-level `lines` field (types/teamSummary.ts's Lines:
// forward trios/defense pairs/PP units, same season + conditional
// last_n shape). Both carry an explicit "games with shift data, not
// every game played" cut (games_with_shift_data/games_played/
// through_date) that the site MUST render -- NHL's real shift-chart
// API has scattered coverage gaps and its legacy HTML-report fallback
// is confirmed dead (docs/DATA-SOURCES.md 1.10.5), so a real Red Wings
// season can have shift data for well under half its games right now.
// Never render these as "tonight's lines" or imply full-season
// coverage.
//
// Bumped to 16 (forward-trio effectiveness, 2026-12-23): mirrors
// pipeline/wingdex_pipeline/schema_version.py's 15 -> 16 bump --
// team_summary.schema.json gains a required top-level
// `line_effectiveness` field (types/teamSummary.ts's
// LineEffectiveness: status, the qualifying-game cut, the team's own
// 5v5 baseline, and most_effective/least_effective TrioEffectiveness
// entries) -- the home page's "most/least effective line of the
// season" cards, ranked by shot-attempt share relative to the team
// baseline, never by goals. NHL only: PWHL has no shot-event data on
// disk at all, so this field's status is always
// "not_available_for_league" there. Same bump also fixes a real bug:
// "last N games" on the Lines card and a player's Deployment section
// previously required the team's literal last N games BY FULL
// SCHEDULE to all have shift data (almost never true given NHL's
// scattered coverage gaps) -- it now means the last N games THAT HAVE
// shift data. `deployment`/`lines` each gain a top-level
// `latest_game_date` (the team's most recently PLAYED game regardless
// of shift coverage) and each scope (season/last_n) gains its own
// `since_date` alongside the existing `through_date`, so a last-N
// window can be labelled with real dates ("last 5 games with shift
// data, Nov 12 to Dec 3") instead of a bare count, and the site can
// flag staleness when that window is older than the team's latest
// game.
//
// Bumped to 17 (PWHL shot events, Phase 1+2, 2026-12-23): mirrors
// pipeline/wingdex_pipeline/schema_version.py's 16 -> 17 bump --
// player_metrics.schema.json gains a required top-level `shot_summary`
// field (types/player.ts's ShotSummary: shots-by-strength-state, no
// zone/orientation needed -- see ShotSummarySection.astro, rendered
// instead of ShotZoneSection.astro for a league with
// capabilities.shot_events but not capabilities.shot_location, PWHL
// this round). team_summary.schema.json's existing `line_effectiveness`
// trio entries (types/teamSummary.ts's TrioEffectivenessEntry) gain
// nullable `slot_for`/`slot_against` (joining the already-nullable
// slot_for_per_60/slot_against_per_60) -- LineEffectivenessCard.astro
// now hides that row entirely when both are null, rather than showing
// an empty "— / —", since a league without zone data has nothing to
// show there at all. capabilities.line_effectiveness is also true for
// PWHL now (real shot events exist to attribute to forward trios).
//
// Bumped to 18 (orientation-derivation + jersey-number task, 2026-12-23):
// mirrors pipeline/wingdex_pipeline/schema_version.py's 17 -> 18 bump.
// Two independent changes: (1) PWHL shot orientation is now derived per
// (game, period) instead of being permanently null (see
// docs/DATA-SOURCES.md 2.14) -- `capabilities.shot_location` flips to
// `true` for PWHL, so ShotZoneSection.astro now renders for PWHL too
// (same component NHL already used, not a new one). `player_metrics.
// schema.json`'s `shot_zones` object (types/player.ts's `ShotZones`)
// gains `shots_placed`/`shots_unoriented`, always shown as a coverage
// line ("placed N of M shots") -- always `shots_placed === total_shots`
// for NHL. (2) `player_metrics.schema.json` gains a required top-level
// `jersey_number` field (types/player.ts's `PlayerDoc.jersey_number`,
// `number | null`) -- rendered in the player-page hero strip next to
// the new initials-avatar badge (PlayerPage.astro).
//
// Bumped to 19 (real-rink-graphic + CSS-only shot-filters task,
// 2026-12-23): mirrors pipeline/wingdex_pipeline/schema_version.py's
// 18 -> 19 bump. `player_metrics.schema.json`'s `shot_zones.shots[]`
// item (types/player.ts's `RawShotDot`) gains a required
// `strength_state` field (reusing `ShotEvent.strength_state`) --
// drives the site's new CSS-only outcome/strength shot filters
// (`:has()`, no script). A GOALIE's `shot_zones` now also populates
// `shots[]` (types/player.ts's `GoalieShotZones.shots`) -- every shot
// he FACED, plottable on the same rink diagram a skater's own shots
// use (ShotDotRink.astro is now shared by both roles; the old
// zone-shaded-only `ShotZoneRink.astro` is retired). Unrelated but
// landing in the same bump: `config/leagues.json`'s `shot_zones.zones`
// were retiled into a full, gapless real-feet partition of the
// offensive zone (both leagues now share the IDENTICAL zone list --
// PWHL's x_norm/y_norm are converted to real feet before a zone
// lookup, not left in the feed's own raw units) -- values only, no
// type change, but real zone-key renames (`neutral_other` ->
// `long_range_other`, new `left_wing`/`right_wing`/
// `other_offensive_zone`) that any hardcoded zone-key string in this
// site would need to account for (checked: `zoneLabel.ts` already
// reads a zone's label generically from config, no hardcoded keys to
// update).
//
// Bumped to 20 (player-page rebalance task, 2026-12-23): mirrors
// pipeline/wingdex_pipeline/schema_version.py's 19 -> 20 bump --
// player_metrics.schema.json gains a required top-level `season_games`
// array (types/player.ts's PlayerDoc.season_games, same GameEntry row
// shape as the existing `last10_games`) -- the player's FULL season
// game-by-game log, not just the rolling window. Last10GamesTable.astro
// now reads this instead of last10_games, showing the most recent 10
// games always and the rest inside a native <details> "Show all N
// games" element (no JS). last10_games stays exactly as it was (still
// scoped to the league's own rolling-window size) -- it's what the
// Last 10 box-score comparison row at the top of the page still
// measures against; this is a separate, additional field, not a
// replacement.
//
// Bumped to 21 (bio task, 2026-12-23): mirrors pipeline/
// wingdex_pipeline/schema_version.py's 20 -> 21 bump -- player_metrics.
// schema.json gains three new required top-level fields, all nullable:
// `height_in` (inches), `weight_lb` (pounds), `shoots_catches` ("L"/
// "R"). Shown in the player-page hero strip (e.g. `6'0" - 185 lb -
// Shoots L`), via lib/format/bio.ts -- any missing piece is omitted,
// and the whole line is omitted if all three are null (a player whose
// bio hasn't been fetched yet; see pipeline's metrics/bio.py for why
// this converges over several nightly runs rather than all at once).
// Bumped to 22 (deployment-card new-insights task, 2026-12-23): mirrors
// pipeline/wingdex_pipeline/schema_version.py's 21 -> 22 bump -- each
// DeploymentScope (season/last_n) gains three new required fields:
// `special_teams_rank` (this player's own PP/PK ice-time rank among
// his own position group), `shift_length_vs_group` (his average shift
// length vs. his group's own pooled average, labelled longer/shorter/
// typical), and `impact` (on-ice-vs-off-ice and with/without-his-top-
// linemate 5v5 shot-attempt-share splits, shrunk toward the team's own
// baseline the same way a line_effectiveness trio already is). See
// types/player.ts's SpecialTeamsRank/ShiftLengthVsGroup/PlayerImpact.
//
// Bumped to 23 (PWHL points-rule bug fix, 2026-12-30): mirrors
// pipeline/wingdex_pipeline/schema_version.py's 22 -> 23 bump --
// team_record.schema.json gains `excluded_games` (top-level), `ot_wins`
// (TeamStandingsRow, PWHL only), and `tie_note` (RankOf, PWHL only). This
// bump is pure bookkeeping for THIS constant specifically, since
// team_record.json carries no `schema_version` field at all (it's fully
// rewritten every run, same as team_summary/player_metrics, so it has
// never needed this site-side staleness check) -- kept in step with the
// pipeline's own counter purely for documentation, per the established
// convention every prior bump followed.
//
// Bumped to 24 (Adolfsson reconciliation-crash fix, 2026-12-30): mirrors
// pipeline/wingdex_pipeline/schema_version.py's 23 -> 24 bump --
// player_metrics.schema.json's `game_entry` $def (types/player.ts's
// GameEntry, used by both `last10_games` and `season_games`) gains a
// required `toi_unavailable_reason` field (string | null). Non-null
// only for the real, confirmed PWHL case where a skater is credited by
// the league's own peer table with an appearance for which our own
// shift data has no usable per-game TOI row -- that game still counts
// toward games played (toi_seconds stays null, never a fabricated 0),
// it just can't be measured. No new UI added for this field this round
// -- the existing null-TOI rendering in Last10GamesTable.astro ("—")
// already conveys "unknown" without needing new markup; this bump
// exists so the site's schema validation doesn't reject the new field.
export const SUPPORTED_SCHEMA_VERSION = 24;
