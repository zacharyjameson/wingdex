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

Bumped again 2026-12-17 (Raymond last-10-window investigation + per-game
stats): a player doc gains a top-level `last10_window` field (games_count/
start_date/end_date/is_full_window for the rolling window actually used),
and `stats` gains four new entries for skaters (`points_per_game`/
`shots_per_60`/`hits_per_60`/`blocked_shots_per_60`'s already-existing
per-60 keys are unchanged; the new ones are their per-game counterparts --
see metrics/rates.py's SKATER_RATE_SPECS and config/leagues.json). Each new
per-game stat_definition carries its own full stat_entry shape (percentile,
trend, form, career) -- nothing new in the schema's own shape there, just
more entries in an already-open-ended array. This bump's REAL effect is on
career_baseline.schema.json's `baselines` dict: a baseline file written
before this change has no `points_per_game`/`shots_per_game`/
`hits_per_game`/`blocked_shots_per_game` keys, and
`ensure_career_baselines` must treat that as stale (rebuild, not reuse) so
those four stats' career comparisons don't silently show
"no data" forever for a player whose baseline predates this change.

Bumped again 2026-12-18 (last-10 box-score table, round 2 of the
Raymond investigation): a player doc gains three top-level fields --
`last10_totals`/`season_totals_with_team` (plain, unranked box-score
sums over the rolling window and the season-with-team window,
respectively -- goals/assists/points/shots/hits/blocked_shots/
plus_minus/pim/avg_toi_seconds for a skater, shots_against/saves/
goals_against/save_pct/avg_toi_seconds for a goalie, the other role's
fields always null, same flat-shape convention `style_entry` already
established) and `last10_games` (the same rolling window, one entry
per game: game_id/game_date/opponent/home_away plus that one game's
own numbers, role-nulled the same way). None of this replaces the
existing per-stat `trend`/`form`/`career` machinery -- it's a parallel,
plain-counts view for the "what actually happened" table at the top of
a player page, not a new ranking. See metrics/player_metrics.py's
`_skater_totals_block`/`_goalie_totals_block`/`_skater_game_entry`/
`_goalie_game_entry`.

Bumped again 2026-12-18 (first real `--source live` run, "SAMPLE DATA"
site banner): player-metrics and team-summary documents gain a
top-level `data_source` field (`"live"` or `"fixtures"`, taken verbatim
from the pipeline's own `--source` flag) so the site can render a
visible "SAMPLE DATA, not real stats" banner driven by data, not by
which directory happened to be read -- see docs/ARCHITECTURE.md "Site
data directory: real vs. sample" and
`site/src/components/SampleDataBanner.astro`.
`career_baseline.schema.json` itself does NOT change shape for this bump
-- career baselines are internal pipeline state, never read by the site,
so they have no `data_source` to carry. The shared counter still moves
(see this module's own docstring on why), which is exactly the case
`wingdex_pipeline/migrations.py`'s `migrate_any_role_baseline_v5_to_v6`
exists for: a pure schema_version bump, no data change, so it never
needs the (currently broken, see docs/DATA-SOURCES.md 1.9.3) live career
endpoint.

Bumped again 2026-12-18 (docs/DATA-SOURCES.md 1.9.3 resolved -- the
name-filtered, `isAggregate=true` career fetch): `career_baseline.
schema.json`'s `prior_seasons_included` field changes MEANING, not just
presence. The old playerId-filtered fetch returned one row per prior
season, so this field used to be the exact list of season ids actually
summed. The new fetch asks the API to pre-aggregate every matching
season into a SINGLE row (confirmed live -- a real multi-season,
multi-team career collapses to one row, not one row per season), which
means this pipeline can no longer see which individual seasons
contributed. The field is now `[]` for `no_prior_seasons`, or
`[season_lo, season_hi]` (the two-element query bound actually used,
e.g. `[19171918, 20252026]`) otherwise -- NOT an enumerated list. No
live refetch is strictly required to represent old data under this
new meaning (an old file's own `prior_seasons_included` could be
collapsed to `[min, max]` in place), but since the career endpoint is
no longer broken, every file is simply refetched fresh rather than
migrated -- see `ensure_career_baselines`' normal staleness path and
the 2026-12-18 full-roster backfill.

Bumped again (Phase A, point streaks): a player doc gains a top-level
`streaks` field for skaters (`current_point_streak`/`longest_point_streak`/
`current_pointless_streak`, `status: "not_applicable"` with every
sub-block null for a goalie) -- see `metrics/streaks.py` and
`docs/METRICS.md` "Point streaks." A stat_entry's `form.last10` entry
also gains a `basis` field ("rate" | "streak" | "both" | null): the
existing last-10 "on fire" tag can now fire from a streak test as well
as the pre-existing rate-based test (see `metrics/form.py`'s
`classify_last10_form` and `config/leagues.json`'s new `streak_form`
block), and `basis` records which test(s) actually fired so the site
can say why ("On fire: 7-game point streak"). `career_baseline.schema.json`
does NOT change shape for this bump -- streaks are computed purely from
this season's own per-game rows, never a career baseline -- so this is
pure schema_version bookkeeping for that file, the same situation the
5 -> 6 bump was in (see `migrations.py`'s `migrate_any_role_baseline_v8_to_v9`).

Bumped again (Phase B, PWHL/Detroit Clutch pipeline): `player_metrics.
schema.json`'s `form_entry.status`, `style_entry.status`, and
`stat_entry.career.status` enums each gain one new value,
`"not_available_for_league"` -- an honest status for a league whose
`config/leagues.json` `capabilities.advanced_metrics` is False (PWHL
this version), meaning career-baseline comparison, style archetypes,
and the rate-based (percentile+trend) path to a form tag are not a
thing for this league at all yet, not merely a sample-size gap more
games could resolve (see `metrics/form.py`'s `rate_form_supported`/
`career_supported` params and `metrics/style.py`'s
`not_available_for_league_style`). No existing field gains a new
required key and no NHL document's shape changes at all -- every
already-written NHL player doc stays valid as-is against the new
schema (the enums only grew). `career_baseline.schema.json` doesn't
carry any of these three fields and so doesn't change shape either --
pure schema_version bookkeeping for that file, same situation the
8 -> 9 bump was in.

Bumped again (Phase C, PWHL gameshifts): `game_player_stats.schema.json`
gains three new required top-level fields -- `skater_toi_available`
(bool), `skater_toi_source_endpoint`/`skater_toi_raw_response_hash`
(nullable string) -- carrying provenance for the SEPARATE gameshifts
fetch that now supplies PWHL skater TOI (see `sources/pwhl.py`'s
`merge_shifts_into_game_document` and `ingest.py`'s
`enrich_pwhl_games_with_shifts`). Always `True`/`None`/`None` for NHL
(whose boxscore call already carries skater TOI directly -- nothing to
attribute to a second endpoint). `player_metrics.schema.json` does NOT
change shape for this bump (no new field/status value on that
contract) -- splitting `config/leagues.json`'s single `advanced_metrics`
capability into `rate_form`/`style`/`career` only changes which EXISTING
statuses get reached for PWHL (e.g. `style.season.status` can now
actually be `"ok"`/`"limited_sample"` instead of always
`"not_available_for_league"`), not the set of allowed values. Neither
schema affects `career_baseline.schema.json`'s own shape -- pure
bookkeeping for that file, same situation the 8->9/9->10 bumps were in
(see `migrations.py`'s `migrate_any_role_baseline_v10_to_v11`). Game
documents themselves are NOT migrated by that module (only career
baselines are -- see migrations.py's module docstring on scope): an
already-ingested PWHL game file written before this bump is missing the
three new fields entirely and will fail schema validation on its next
read; `ingest.py`'s own `enrich_pwhl_games_with_shifts` rewrites every
PWHL game file it touches (merging in the new fields) regardless of
whether shifts were already attempted, the first time `run` executes
after this change -- see that function's own docstring.

Bumped again (styling pass v2, skater-leader floor scaling): `team_summary.
schema.json` gains a new required top-level field, `team_games_played`
(the team's own ingested game count), and `min_games_played_for_leaders`
now carries the EFFECTIVE floor actually applied (`min(configured_floor,
team_games_played)`) rather than always echoing config/leagues.json's
raw, full-season-sized number verbatim -- see metrics/team_summary.py's
module docstring, "Skater leader floor, scaled early in a season." Fixes
a real bug: PWHL's configured floor (4 games) could exceed the Clutch's
actual games played early this season, silently emptying every skater
leader list even though every active player had played every game so
far. `team_summary.py` fully rewrites this document every run (same as
every other bump's reasoning above), so no migration is needed; this is
pure schema_version bookkeeping for `career_baseline.schema.json`, which
doesn't carry either field.

Bumped again (early-read percentiles via shrinkage, 2026-12-22 -- see
`metrics/shrinkage.py`/`metrics/confidence.py`): `player_metrics.
schema.json` gains a new required top-level `confidence` field
(`{season, last10_style}`, each `{tier, games_played}` -- see
`metrics/confidence.py`'s `classify_confidence_tier`) and a new
required `confidence_tier` field on both `stat_entry` and
`style_entry`; `stat_entry.status` gains one new enum value,
`"early_read"`, and `style_entry.status`'s existing
`"insufficient_games"`/`"insufficient_window_toi"` values now mean
something narrower than before (see that enum's own description) --
below the small early-read floor, not below a full rolling window.
`team_summary.schema.json`'s `leaders.save_pct` changes shape, from an
object (`{min_shots_against, entries}`) to a plain array of
`goalie_leader_entry` (which itself gains `gaa`/`confidence_tier`) --
the old shots-against floor no longer hides a low-sample goalie from
this list. Both documents are fully rewritten every run (same
reasoning as every bump above), so no migration is needed for either;
this is pure schema_version bookkeeping for `career_baseline.
schema.json`, which carries neither field -- same situation the
8->9/9->10/11->12 bumps were in (see `migrations.py`'s
`migrate_any_role_baseline_v12_to_v13`).

Bumped again (shot-location zones, 2026-12-22 -- see `metrics/
shots.py` and `sources/nhl.py`'s `parse_play_by_play_shots`/
`normalize_shot_coords`): `player_metrics.schema.json` gains a new
required top-level `shot_zones` field -- for a skater, a per-zone
shots/goals/shooting_pct/share_of_shots breakdown plus a shot-type
split; for a goalie, a per-zone shots-faced/goals-against/save_pct
breakdown plus the noise-gated "most goals allowed from X" insight
(zone key and numbers only, no pre-written sentence -- the site
composes the sentence from config/labels.json plus the zone's own
`label` in data/league_capabilities.json). `status` is
`"not_available_for_league"` when `capabilities.shot_location` is
False, `"no_shots_recorded"` when it's True but this team/player has
no shots on file yet (shots ingestion is NHL-only so far -- see Open
items), or `"ok"`. `player_metrics.py` is fully rewritten every run
(same reasoning as every bump above), so no migration is needed; this
is pure schema_version bookkeeping for `career_baseline.schema.json`,
which carries neither field -- same situation every bump above was in.
Bumped again (Phase 3, linemates/lines, 2026-12-22 -- see metrics/
lines.py/metrics/deployment.py and docs/DATA-SOURCES.md 1.9/1.10/
2.11/2.12): `player_metrics.schema.json` gains a new required
top-level `deployment` field (role, top-3 5v5 linemates, PP unit, best
PK partner, TOI split by strength state, season + conditional last_n
scopes) and `team_summary.schema.json` gains a new required top-level
`lines` field (forward trios/defense pairs/PP units, same season +
conditional last_n shape). Both share one honesty contract that
differs from every earlier bump: NHL's real shift-chart API has
scattered coverage gaps and its legacy HTML-report fallback is
confirmed dead (docs/DATA-SOURCES.md 1.10.5, 2026-12-22 live rollout),
so these two fields are explicitly scoped to "games with shift data on
disk," carrying `games_with_shift_data`/`games_played`/`through_date`
so the site can render "based on N of M games" rather than imply
full-season or "tonight's" coverage -- a real Red Wings season can
have shift data for well under half its games right now. `config/
leagues.json` gains `capabilities.deployment` (true for both NHL and
PWHL) and a per-league `deployment.min_strength_segment_seconds`
(smoothing threshold for the strength-state sweep's own second-by-
second noise -- see deployment.py's module docstring on why smoothing
is a real mitigation, not a cure, and why a single instant's strength
state must never be read or displayed regardless of threshold). Both
documents are fully rewritten every run (same reasoning as every bump
above), so no migration is needed for either; this is pure
schema_version bookkeeping for `career_baseline.schema.json`, which
carries neither field -- same situation every bump above was in (see
`migrations.py`'s most recent bridge function for the pattern, though
no new one is needed here since nothing about THIS bump touches a
career baseline's own shape).

Bumped again (forward-trio effectiveness, 2026-12-23 -- see metrics/
line_effectiveness.py): `team_summary.schema.json` gains a new
required top-level `line_effectiveness` field (status, the qualifying-
game cut, the team's own 5v5 baseline, and `most_effective`/
`least_effective` trio entries) -- the home page's "most/least
effective line of the season" cards, ranked by shot-attempt share
relative to the team baseline, never by goals. NHL only this round:
PWHL has no shot-event data on disk at all (`data/pwhl/det/` has no
`shots/` directory -- building it was out of scope for the task this
feature was built under), so `capabilities.line_effectiveness` is
false for PWHL and the field's status is always
`"not_available_for_league"` there. Same bump also fixes a real bug in
`metrics/lines.py`'s `compute_team_lines_and_deployment`: "last N
games" previously required the team's actual last N games BY FULL
SCHEDULE to all have shift data (almost never true given NHL's
scattered coverage gaps); it now means the last N games THAT HAVE
shift data. `player_metrics.schema.json`'s `deployment` field and
`team_summary.schema.json`'s `lines` field both gain `latest_game_date`
(the team's most recently PLAYED game regardless of shift coverage),
and each scope (`deployment_scope`/`lines_scope`) gains its own
`since_date` alongside the existing `through_date`, so a last-N window
can be labelled with its real dates ("last 5 games with shift data,
Nov 12 to Dec 3") instead of a bare count. `config/leagues.json` gains
`capabilities.line_effectiveness` and a per-league `line_effectiveness`
block (shared-minutes floor/established tier, shrinkage prior
strength, style-label threshold -- all PROPOSED, not owner-locked).
`team_summary.py` is fully rewritten every run (same reasoning as every
bump above), so no migration is needed for it; this is pure
schema_version bookkeeping for `career_baseline.schema.json`, which
carries none of these fields -- same situation every bump above was in
(see `migrations.py`'s `migrate_any_role_baseline_v15_to_v16`).

Bumped again (PWHL shot events, Phase 1+2, 2026-12-23 -- see
`sources/pwhl.py`'s `parse_play_by_play_shots`/`get_play_by_play`,
`ingest.py`'s `ingest_pwhl_team_shots`, `metrics/shots.py`'s new
`skater_shot_summary_by_strength`/`goalie_shot_summary_by_strength`,
and docs/DATA-SOURCES.md 2.13). PWHL now has real per-game shot events
(play-by-play `shot`/`blocked_shot`, NOT `goal` -- every goal also
appears as a `shot`, and counting both would double-count), so
`ShotEvent.x_norm`/`y_norm`/`zone` widen from always-non-null to
nullable (null for PWHL, since there is still no per-period attacking-
direction derivation -- 2.12.3's finding stands), and `ShotEvent` gains
a new optional `shot_quality` field (the feed's own "Quality on net"/
"Non quality blocked"/etc. label, NHL's shots leave it null).
`GameShotsDocument` gains three new required fields --
`scorer_on_ice_goals_checked`/`scorer_on_ice_goals_matched` (the
scorer-on-ice alignment check against this game's own shift data) and
`line_attribution_reliable` (false when that check falls below
`ingest.py`'s `SCORER_ON_ICE_RELIABILITY_THRESHOLD`, excluding the game
from line-effectiveness trio attribution specifically -- its shots are
still written and still back the simpler per-player shot_summary
below) -- always `0`/`0`/`True` for NHL (whose strength tagging comes
from `situationCode` independently, never needing this check).
`player_metrics.schema.json` gains a new required top-level
`shot_summary` field (shots-by-strength-state, no zone/orientation
needed -- works for any league with `capabilities.shot_events`,
rendered on the site only where `shot_location` is false). `config/
leagues.json` gains `capabilities.shot_events` (true, both leagues),
corrects PWHL's `capabilities.shot_location` from an unimplemented
placeholder `true` to its honest `false`, and flips PWHL's
`capabilities.line_effectiveness` to `true` (real shot events now
exist to attribute to forward trios) -- `team_summary.schema.json`'s
existing `line_effectiveness` trio entries gain nullable
`slot_for`/`slot_against` (joining the already-nullable
`slot_for_per_60`/`slot_against_per_60`) so a league without zone data
gets `null` there, never a false `0` (see `metrics/line_effectiveness.
py`'s `zone_data_available` param). Shots files are written once and
never auto-rewritten (same precedent as shifts -- a bad one's fix is
"delete and rerun," not a migration); every other touched document
(`player_metrics`, `team_summary`) is fully rewritten every run, so no
migration is needed for those. Pure schema_version bookkeeping for
`career_baseline.schema.json`, which carries none of these fields --
same situation every bump above was in (see `migrations.py`'s
`migrate_any_role_baseline_v16_to_v17`).

v17 -> v18 (orientation-derivation + jersey-number task, 2026-12-23):
two independent, unrelated shape changes landed together in the same
session, both covered by one bump. (1) PWHL shot orientation is now
derived per (game, period) instead of being permanently null
(`sources/pwhl.py`'s `derive_period_orientations`/
`parse_play_by_play_shots` -- see docs/DATA-SOURCES.md 2.14 for the
real per-game/period results and the algorithm) -- `ShotEvent.x_norm`/
`y_norm`/`zone` are unchanged in shape (already nullable since the
v16->v17 bump) but now actually populated for a PWHL period whose
evidence (goal anchors + mutual constraint, cross-checked by shot
medians) agrees; `config/leagues.json`'s `pwhl.capabilities.
shot_location` flips from `false` to its now-honest `true`, and its
`shot_zones` block gains `rink_center_x`/`rink_center_y` (285/145, the
mirror point orientation and normalization both use).
`player_metrics.schema.json`'s `shot_zones` object gains
`shots_placed`/`shots_unoriented` (split of `total_shots`/
`total_shots_faced` into oriented vs. not -- `metrics/player_metrics.
py`'s `_skater_shot_zones`/`_goalie_shot_zones` now filter to
`zone is not None` before building zone aggregates/the rink-dot list/
the goalie insight, so an unoriented shot is never force-fit into a
zone; always `shots_placed == total_shots`/`shots_unoriented == 0` for
NHL). (2) `player_metrics.schema.json` gains a new required top-level
`jersey_number` field (int or null -- the jersey-numbers task; value
read from the player's most recent `own_games` row's already-parsed
`sweater_number`/`jersey_number`, no new fetch for either league).
Neither change touches `career_baseline.schema.json`'s own fields --
pure bookkeeping bridge again (`migrations.py`'s
`migrate_any_role_baseline_v17_to_v18`). Shots files keep the
"written once, delete-and-rerun to fix" precedent -- the 3 real
Clutch games' shots files were deleted and regenerated from already-
cached raw play-by-play (zero live calls) to pick up real orientation.

v18 -> v19 (real-rink-graphic + CSS-only shot-filters task, 2026-12-23):
`player_metrics.schema.json`'s `shot_zones.shots[]` item gains a new
required `strength_state` field (ev/pp/pk/other, reused straight off
`ShotEvent.strength_state`) -- powers the site's CSS-only outcome/
strength shot filters (`:has()`-driven, no script). A GOALIE's
`shot_zones` now also populates `shots[]` (previously always empty/
absent for a goalie, whose rink was a zone-shaded aggregate only) --
every shot he FACED (goal against or save), plottable on the same real
rink diagram a skater's own shots use (`metrics/player_metrics.py`'s
`_goalie_shot_zones`; no per-role coordinate flip needed, since a shot
FACED is already normalized toward the SHOOTER's attacking direction,
which for a shot on this goalie already points at his own net).
Unrelated but landing in the same bump: `config/leagues.json`'s
`shot_zones.zones` were retiled into a full, gapless partition of the
real offensive zone (both leagues now share the identical real-feet
zone list -- new `left_wing`/`right_wing` zones fill a real gap the
old map had between `high_slot`'s y-range and the point zones at that
same x-depth; `neutral_other` renamed `long_range_other`; new
`other_offensive_zone` in-zone safety-net catch-all) and PWHL's
`x_norm`/`y_norm` are now converted to real FEET (new `units_per_foot_
x`/`units_per_foot_y` config constants, `sources/pwhl.py`'s
`_units_to_feet`) instead of staying in the feed's own raw units --
values only, no new required field, but a real behavior change to
already-written PWHL shot documents (regenerated from already-cached
raw play-by-play, zero live calls). Pure bookkeeping bridge again for
`career_baseline.schema.json` (`migrations.py`'s
`migrate_any_role_baseline_v18_to_v19`) -- carries none of these
fields.

v19 -> v20 (player-page rebalance task, 2026-12-23): `player_metrics.
schema.json` gains a new required top-level `season_games` array --
every game this player has played WITH THIS TEAM this season
(own_games, unsliced; same game_entry row shape as the existing
`last10_games`, which stays scoped to this league's own rolling-window
size -- 10 for NHL, 3 for PWHL -- and is NOT superseded by this new
field). The site's game log now shows the most recent 10 of
`season_games` always, with the rest inside a native `<details>` "Show
all N games" (no JS) instead of the old plain table that only ever
showed the rolling window. Pure bookkeeping bridge again for
`career_baseline.schema.json` (`migrations.py`'s
`migrate_any_role_baseline_v19_to_v20`) -- carries neither `last10_games`
nor `season_games`.

v20 -> v21 (bio task, 2026-12-23): `player_metrics.schema.json` gains
three new required top-level fields -- `height_in`/`weight_lb` (int or
null) and `shoots_catches` ("L"/"R"/null) -- shown in the player-page
hero strip. Sourced from a new, write-once `data/<league>/bio/
<player_id>.json` file per player (metrics/bio.py; NOT itself part of
the pipeline/site schema contract, same as game_player_stats -- never
read by the site directly) via NHL's `roster/{team}/current` (bulk) +
`player/{id}/landing` (per-player fallback, capped) or PWHL's per-player
`view=player&category=profile` (capped) -- see docs/DATA-SOURCES.md
1.11/2.16. All three fields are null for a player whose bio hasn't been
fetched yet; this converges over several nightly runs by design, never
instantly, given each real endpoint's own small per-run call cap. Pure
bookkeeping bridge again for `career_baseline.schema.json`
(`migrations.py`'s `migrate_any_role_baseline_v20_to_v21`) -- a career
baseline carries no bio data of any kind.

v21 -> v22 (deployment-card new-insights task, 2026-12-23): each
`player_metrics.schema.json` `deployment_scope` (season/last_n) gains
three new required fields. (1) `special_teams_rank` -- this player's
own PP/PK ice time rank among his SAME position group's (forward/
defense) teammates this scope, never cross-position (`metrics/
lines.py`'s `_special_teams_rank`). (2) `shift_length_vs_group` -- his
own average shift length against his group's own pooled (usage-
weighted) average this scope, labelled longer/shorter/typical past a
PROPOSED +-5-second threshold (`metrics/lines.py`'s
`_shift_length_vs_group`, `SHIFT_LENGTH_LABEL_THRESHOLD_SECONDS`). Both
computed purely from already-aggregated shift data (`AggregatedDeployment`),
no new data dependency. (3) `impact` -- an `on_ice` (on-ice-vs-off-ice
5v5 shot-attempt share) and a `with_without_top_linemate` (shift-
together-vs-shift-apart 5v5 shot-attempt share against this scope's own
`top_linemates_5v5[0]`) split, both shrunk toward this team's own 5v5
baseline the same way a line_effectiveness trio already is (new
`metrics/impact.py`, reusing `metrics/line_effectiveness.py`'s
`GameRecord`/`TeamBaseline`/`compute_team_baseline`/
`_line_attribution_reliable`/`_load_game_record` directly -- same
qualifying-games cut, same shrinkage machinery, n=2 instead of n=3).
Gated by the SAME `league_config.line_effectiveness_supported` flag
that feature already uses (identical two data dependencies: shift +
shot), not a new capability flag; `config/leagues.json` gains a small
`on_ice_impact` block per league (`min_on_ice_toi_minutes`/
`established_on_ice_toi_minutes`, PROPOSED, games_per_season-scaled)
while the with/without split reuses `line_effectiveness`'s own
`min_shared_toi_minutes`/`established_shared_toi_minutes`/
`shrinkage_k_minutes`/`settling_exposure_fraction` outright (same "two
players sharing ice" exposure unit as a trio, n=2 not n=3). Every
status enum follows the established honest-status-enum convention: the
SAME key set in every branch, nulled out where not applicable/
insufficient, never a variable per-status shape. `team_summary.
schema.json` and `career_baseline.schema.json` are both unaffected --
pure bookkeeping bridge again for the latter (`migrations.py`'s
`migrate_any_role_baseline_v21_to_v22`).

v22 -> v23 (PWHL points-rule bug fix, 2026-12-30): `team_record.schema.json`
gained three things for PWHL standings. (1) A new required top-level
`excluded_games` field (array, always `[]` for NHL) -- a completed
PWHL game whose finish type (regulation/overtime/shootout) can't be
determined from the scorebar feed's own `GameStatusStringLong` field is
now EXCLUDED from every team's record rather than guessed at, and
listed here with its own `reason`; `completeness.py`'s
`check_team_record_completeness` was widened to accept (and warn about,
never silently swallow) exactly that many missing game files for the
tracked team. (2) `team_standings_row` gained an optional `ot_wins`
field (overtime-or-shootout wins, combined into one count -- PWHL
only, null for NHL) alongside the existing `regulation_wins`, so the
site can render the league's real four-number RW-OTW-OTL-RL record
instead of the NHL's own three-number W-L-OTL shape. (3) `rank_of`
gained an optional `tie_note` field (PWHL only; null for NHL, whose
real standings/now sequence has no ties) -- set when a PWHL team is
tied with another on every tiebreak criterion `parse_pwhl_standings`
can compute (points, points %, regulation wins, regulation-plus-
overtime wins), so a tie is marked visibly rather than arbitrarily
broken. The REAL bug this bump fixes: `parse_pwhl_standings` previously
used the NHL's 2-1-0 points system (2 for ANY win, 1 for an OT/shootout
loss) instead of the PWHL's own published 3-2-1-0 system (3 for a
regulation win, 2 for an OT-or-shootout win, 1 for an OT-or-shootout
loss), and inferred which specific losses were OT losses by marking the
N most recent ones from a cumulative total rather than reading each
game's own result -- both are gone, replaced by a full per-game
rebuild (`pwhl_game_finish_type`, `_pwhl_team_game_outcome`,
`_assign_ranks_with_ties`). `team_record.py` is fully rewritten every
run (same reasoning as every bump above), so no migration is needed for
it; this is pure schema_version bookkeeping for `career_baseline.
schema.json`, which carries none of these fields -- same situation
every bump above was in (see `migrations.py`'s
`migrate_any_role_baseline_v22_to_v23`). NHL's own standings derivation
(`sources/nhl.py`) is completely unchanged.

v23 -> v24 (Adolfsson reconciliation-crash fix, 2026-12-30):
`player_metrics.schema.json`'s `game_entry` $def gains a required
`toi_unavailable_reason` field (string|null) -- non-null only for the
"appearance with unknown TOI" exception `completeness.py`'s module
docstring item 2 and `check_player_games_reconciliation` now implement
(a PWHL skater credited by the league peer table with a game our own
shift data has no usable row for). `player_metrics.py` is fully
rewritten every run, so no migration is needed for it; this is pure
schema_version bookkeeping for `career_baseline.schema.json`, which
carries no `game_entry` rows at all -- same situation every bump above
was in (see `migrations.py`'s `migrate_any_role_baseline_v23_to_v24`).
"""

from __future__ import annotations

CURRENT_SCHEMA_VERSION = 24
