// Mirrors data/schema/player_metrics.schema.json. Kept as plain types (no
// runtime logic) -- ajv is what actually enforces the shape at build time;
// these types just give the templates type-checking against that same
// shape. If the schema changes, update this file and bump
// SUPPORTED_SCHEMA_VERSION in lib/schemaVersion.ts in the same commit.

export type PositionGroup = "forward" | "defense" | "goalie";
export type Role = "skater" | "goalie";

// Early-read percentiles via statistical shrinkage (schema v13, see
// pipeline/wingdex_pipeline/metrics/confidence.py). "established" is
// the pre-shrinkage behavior, unchanged: a full-sample percentile/style
// computed from the raw value. "settling"/"early_read" mean the number
// is built from a blend of this player's own small sample and his
// position's average (shrinkage), weighted more toward the average the
// smaller the sample -- shown so a reader can tell how much to trust
// it, not hidden. "insufficient" means not even an early read is shown
// (StatStatus "limited_sample" / StyleStatus "insufficient_window_toi").
// "not_applicable" appears only on a StyleEntry for a role/league that
// never gets a style read at all (a goalie, or a league without
// capabilities.style). See config/labels.json's `confidence` block for
// display text.
export type ConfidenceTier = "established" | "settling" | "early_read" | "insufficient" | "not_applicable";

export interface ConfidenceScope {
  tier: ConfidenceTier;
  games_played: number;
}

export interface Confidence {
  season: ConfidenceScope;
  last10_style: ConfidenceScope;
}

export type FormStatus =
  | "ok"
  | "insufficient_games"
  | "insufficient_power"
  | "insufficient_window_toi"
  | "limited_sample"
  | "no_prior_seasons"
  | "not_enough_career_data"
  | "career_baseline_unavailable"
  | "no_data"
  | "not_applicable"
  // Schema v10 (Phase B/C): this league's config/leagues.json
  // capabilities.rate_form (last10/last10-and-season scopes) or
  // .career (season scope's season-vs-career comparison) is false for
  // this stat's scope -- the underlying path doesn't exist for this
  // league at all yet, not merely a sample-size gap more games could
  // resolve. PWHL has rate_form true (Phase C gameshifts) but career
  // still false. See metrics/form.py's rate_form_supported/career_supported.
  | "not_available_for_league";

export interface FormEntry {
  status: FormStatus;
  tag: "on_fire" | "ice_cold" | null;
  label: string | null;
  // last10 scope, on_fire tag only (Phase A, point streaks): which
  // test(s) produced this tag -- "rate" (the pre-existing percentile +
  // trend test), "streak" (a point streak alone cleared
  // config/leagues.json's streak_form bar), or "both". Always null for
  // ice_cold, for every season-scope FormEntry, and whenever tag is
  // null. See data/schema/player_metrics.schema.json's form_entry.
  basis: "rate" | "streak" | "both" | null;
}

export type StyleArchetype =
  | "offensive_menace"
  | "defense_first"
  | "just_punching_things"
  | "offensive_black_hole"
  | "offensive_minded"
  | "cardio_merchant"
  | "defensive_black_hole"
  | "under_the_radar"
  | "balanced_presence"
  | null;

export type StyleStatus =
  | "ok"
  | "limited_sample"
  | "insufficient_games"
  | "insufficient_window_toi"
  | "no_data"
  | "not_applicable"
  // Schema v10 (Phase B/C): this league's config/leagues.json
  // capabilities.style is false -- no per-game skater ice time to
  // build style axes from. PWHL now has this true (Phase C gameshifts).
  // See metrics/style.py's not_available_for_league_style.
  | "not_available_for_league";

export interface StyleAxes {
  offense: number | null;
  shots: number | null;
  hits: number | null;
  blocks: number | null;
}

export interface StyleEntry {
  status: StyleStatus;
  archetype: StyleArchetype;
  label: string | null;
  confidence_tier: ConfidenceTier;
  axes: StyleAxes;
  toi_percentile: number | null;
  relative_plus_minus_per_60: number | null;
}

export type TrendStatus = "ok" | "insufficient_games" | "insufficient_power" | "no_data" | "not_applicable";
export type Direction = "up" | "down" | "no_clear_change" | null;

export interface TrendEntry {
  rolling_value: number | null;
  season_with_team_value: number | null;
  rolling_games_count: number;
  status: TrendStatus;
  direction: Direction;
  direction_label: string | null;
}

export type CareerStatus =
  | "ok"
  | "no_prior_seasons"
  | "not_enough_career_data"
  | "insufficient_power"
  | "no_data"
  | "not_applicable"
  | "career_baseline_unavailable"
  // Schema v10 (Phase B/C): this league's config/leagues.json
  // capabilities.career is false -- no career-history endpoint at all
  // to compare against (PWHL this version, even though rate_form/style
  // are now true), not merely a sample-size gap.
  | "not_available_for_league";

export type CareerThinReason = "season_thin" | "career_thin" | "both" | null;

export interface CareerEntry {
  status: CareerStatus;
  direction: Direction;
  direction_label: string | null;
  reason: CareerThinReason;
  career_value: number | null;
  season_value_for_comparison: number | null;
  // No prior_seasons_count (removed in schema_version 7): the
  // isAggregate=true career fetch collapses every prior season into
  // one row server-side, so the number of distinct seasons played is
  // no longer visible -- see docs/DATA-SOURCES.md 1.9.3. prior_games
  // is the real, directly-summed sample size to show instead.
  prior_games: number;
}

export type StatCategory = "production" | "activity" | "puck_management" | "goaltending" | "efficiency";
// "early_read" (schema v13): confidence_tier is "settling" or
// "early_read" -- percentile comes from a shrunk estimate (see
// ConfidenceTier above) rather than the raw value. "ranked" now means
// specifically confidence_tier "established", not merely "above some
// sample bar" -- see pipeline/wingdex_pipeline/metrics/player_metrics.py.
export type StatStatus = "ranked" | "early_read" | "limited_sample" | "unranked" | "no_data";

export interface StatEntry {
  key: string;
  label: string;
  category: StatCategory;
  headline: boolean;
  caveat: string | null;
  comparability: "scorer_dependent" | null;
  higher_is_better: boolean;
  season_value: number | null;
  status: StatStatus;
  percentile: number | null;
  confidence_tier: ConfidenceTier;
  trend: TrendEntry;
  form: { last10: FormEntry; season: FormEntry };
  career: CareerEntry;
}

export interface MinSample {
  metric: string;
  threshold: number | null;
  actual: number;
}

export interface Last10Window {
  games_count: number;
  start_date: string | null;
  end_date: string | null;
  is_full_window: boolean;
}

// Flat, role-agnostic box-score shape shared by last10_totals and
// season_totals_with_team: a skater's goalie-only fields
// (shots_against/saves/goals_against/save_pct) are always null, and a
// goalie's skater-only fields (goals/assists/points/shots/hits/
// blocked_shots/plus_minus/pim) are always null -- see
// player_metrics.schema.json's totals_entry. avg_toi_seconds is a
// plain mean (sum of each game's toi_seconds / games played), not a
// per-60 rate.
export interface TotalsEntry {
  games: number;
  goals: number | null;
  assists: number | null;
  points: number | null;
  shots: number | null;
  hits: number | null;
  blocked_shots: number | null;
  plus_minus: number | null;
  pim: number | null;
  avg_toi_seconds: number | null;
  shots_against: number | null;
  saves: number | null;
  goals_against: number | null;
  save_pct: number | null;
}

// One game of last10_games -- same role-nulled flat shape as
// TotalsEntry, but this single game's own numbers, no aggregation.
export interface GameEntry {
  game_id: number;
  game_date: string;
  opponent: string | null;
  home_away: "home" | "away" | null;
  goals: number | null;
  assists: number | null;
  points: number | null;
  shots: number | null;
  hits: number | null;
  blocked_shots: number | null;
  plus_minus: number | null;
  pim: number | null;
  toi_seconds: number | null;
  // Non-null only for the "appearance with unknown TOI" exception
  // (completeness.py's module docstring item 2, 2026-12-30): this game
  // counts toward games played, to match the league's own count, but
  // toi_seconds above is null because our own shift data has no usable
  // row for this player this game -- never implies they didn't play.
  toi_unavailable_reason: string | null;
  shots_against: number | null;
  saves: number | null;
  goals_against: number | null;
  save_pct: number | null;
}

// "fixtures" means this document was built from the committed dev/test
// fixtures (pipeline/tests/fixtures/nhl/), not a real live NHL API call
// -- the site shows a "SAMPLE DATA, not real stats" banner whenever it
// sees this, driven by data rather than guessed from which directory
// happened to be read. Shared with teamSummary.ts's TeamSummaryDoc.
export type DataSource = "live" | "fixtures";

export interface HeadlineForm {
  stat_key: string;
  stat_label: string;
  last10: FormEntry;
  season: FormEntry;
}

// Point streaks (Phase A): a pure count of consecutive games THIS
// PLAYER APPEARED IN with at least one point, over every game he's
// played with this team this season -- see
// pipeline/wingdex_pipeline/metrics/streaks.py and docs/METRICS.md
// "Point streaks." Always present for a skater (status "ok"); for a
// goalie, status is "not_applicable" and every sub-block is null.
export type StreaksStatus = "ok" | "not_applicable";

export interface CurrentPointStreak {
  games: number;
  goals: number;
  assists: number;
  points: number;
  start_date: string | null;
}

export interface LongestPointStreak {
  games: number;
  start_date: string | null;
  end_date: string | null;
}

export interface CurrentPointlessStreak {
  games: number;
}

export interface Streaks {
  status: StreaksStatus;
  current_point_streak: CurrentPointStreak | null;
  longest_point_streak: LongestPointStreak | null;
  current_pointless_streak: CurrentPointlessStreak | null;
}

// Shot-location zones (Phase 2, 2026-12-22, see
// pipeline/wingdex_pipeline/metrics/shots.py). "not_available_for_league"
// when capabilities.shot_location is false; "no_shots_recorded" when
// it's true but nothing has been ingested yet for this team/player
// (PWHL, this round); "ok" otherwise. A zone's `label` is NOT carried
// here -- look it up from the league's own `shot_zones.zones` in
// data/league_capabilities.json by `zone` key, same pattern every other
// config-driven label already uses (e.g. config/labels.json's
// `positions` section for position codes).
export type ShotZonesStatus = "ok" | "not_available_for_league" | "no_shots_recorded";

export interface SkaterShotZoneCount {
  zone: string;
  shots: number;
  goals: number;
  shooting_pct: number | null;
  share_of_shots: number;
}

export interface ShotTypeSplitEntry {
  shot_type: string;
  attempts: number;
  share: number | null;
}

export interface GoalieShotZoneCount {
  zone: string;
  shots_faced: number;
  goals_against: number;
  save_pct: number | null;
}

export type GoalieZoneInsightStatus = "ok" | "too_few_shots_to_call" | "not_available_for_league";

export interface GoalieZoneInsight {
  status: GoalieZoneInsightStatus;
  zone: string | null;
  goals_against: number | null;
  shots_faced: number | null;
  team_other_goalies_rate: number | null;
}

// strength_state added for the CSS-only shot-filters task (2026-12-23)
// -- every dot carries both an outcome class and a strength class so
// the filter checkboxes/radios (ShotZoneSection.astro) can hide/show
// dots with pure CSS :has(), no script.
export interface RawShotDot {
  x_norm: number;
  y_norm: number;
  outcome: "goal" | "save" | "miss" | "block";
  strength_state: StrengthState;
}

// shots_placed/shots_unoriented (orientation-derivation task,
// 2026-12-23): split of total_shots/total_shots_faced into shots whose
// (game, period) was confidently oriented (sources/pwhl.py's
// derive_period_orientations) -- those are the only ones counted in
// `zones`/`shots`/`insight` below -- vs. not (real, but with no
// zone/x_norm/y_norm to plot). Always shots_placed === total_shots and
// shots_unoriented === 0 for NHL. The site shows this as a coverage
// line ("placed N of M shots") on every zone chart/table.
export interface SkaterShotZones {
  status: ShotZonesStatus;
  total_shots: number;
  shots_placed: number;
  shots_unoriented: number;
  zones: SkaterShotZoneCount[];
  shot_type_split: ShotTypeSplitEntry[];
  shots: RawShotDot[];
}

// `shots` (real-rink-graphic task, 2026-12-23): every shot this goalie
// FACED (goal against or save -- a block/miss never reached him, same
// SHOT_ON_GOAL_OUTCOMES convention as every other goalie aggregate),
// plottable on the SAME rink diagram a skater's own shots use -- a
// shot's x_norm/y_norm are already normalized so the SHOOTER's team
// attacks positive x, which for a shot FACED by this goalie already
// points at his own net, so no extra per-role flip is needed (see
// ShotDotRink.astro's module comment).
export interface GoalieShotZones {
  status: ShotZonesStatus;
  total_shots_faced: number;
  shots_placed: number;
  shots_unoriented: number;
  zones: GoalieShotZoneCount[];
  shots: RawShotDot[];
  insight: GoalieZoneInsight;
}

// A player doc's shot_zones is one or the other shape depending on
// `role` -- the pipeline never emits both sets of keys on one document
// (see metrics/player_metrics.py's _skater_shot_zones/_goalie_shot_zones).
export type ShotZones = SkaterShotZones | GoalieShotZones;

// Orientation-free shot summary by strength state (PWHL Phase 1,
// 2026-12-23, see pipeline/wingdex_pipeline/metrics/shots.py's
// skater_shot_summary_by_strength/goalie_shot_summary_by_strength).
// Needs only capabilities.shot_events (real shot events), never
// capabilities.shot_location (zone/orientation) -- the one shots view
// that works for a league without zone data. "not_available_for_league"
// when capabilities.shot_events is false; "no_shots_recorded" when
// it's true but nothing is on file yet for this player; "ok" otherwise.
// Computed for NHL too (bookkeeping only), but the site only renders
// this section for a league whose shot_location is false -- see
// ShotSummarySection.astro.
export type ShotSummaryStatus = "ok" | "not_available_for_league" | "no_shots_recorded";

export type StrengthState = "ev" | "pp" | "pk" | "other";

export interface SkaterShotSummaryRow {
  strength_state: StrengthState;
  attempts: number;
  on_goal: number;
  goals: number;
  shooting_pct: number | null;
}

export interface GoalieShotSummaryRow {
  strength_state: StrengthState;
  shots_faced: number;
  goals_against: number;
  save_pct: number | null;
}

export interface SkaterShotSummary {
  status: ShotSummaryStatus;
  total_shots: number;
  by_strength: SkaterShotSummaryRow[];
}

export interface GoalieShotSummary {
  status: ShotSummaryStatus;
  total_shots_faced: number;
  by_strength: GoalieShotSummaryRow[];
}

export type ShotSummary = SkaterShotSummary | GoalieShotSummary;

// Phase 3 (linemates/lines, 2026-12-22, see metrics/lines.py/
// metrics/deployment.py). "ok" is real data; "not_applicable" is a
// goalie (shift data is skater-only by construction); "not_available_
// for_league" is a league whose capabilities.deployment is false;
// "no_shift_data_for_player" is a league that has SOME games with
// shift data but none of them include this specific player (most
// likely a very recent call-up). ALWAYS render games_with_shift_data/
// games_played/through_date when status is "ok" or
// "no_shift_data_for_player" -- "based on N of M games with shift
// data, through <date>" -- never imply full-season or tonight's
// coverage. A real NHL team can have shift data for well under half
// its games right now (docs/DATA-SOURCES.md 1.10.5).
export type DeploymentStatus =
  | "ok"
  | "not_applicable"
  | "not_available_for_league"
  | "no_shift_data_for_player";

export interface LinemateEntry {
  player_id: number;
  shared_seconds: number;
  share_of_own_time: number | null;
  name: string | null;
  position: string | null;
}

// Deployment-card new-insights task (2026-12-23, metrics/lines.py's
// _special_teams_rank). "not_applicable" only when this player has
// neither PP nor PK time at all this scope -- never a forced "rank 1
// of 1". Ranks are scoped to the player's own position group
// (forward vs. defense), same as top_linemates_5v5 already is.
export interface SpecialTeamsRank {
  status: "ok" | "not_applicable";
  pp_rank: number | null;
  pp_group_size: number | null;
  pk_rank: number | null;
  pk_group_size: number | null;
}

// metrics/lines.py's _shift_length_vs_group: this player's own average
// shift length against his position group's own pooled (usage-weighted)
// average, this scope. "insufficient_data" when this player or his
// whole group has no shift data this scope.
export interface ShiftLengthVsGroup {
  status: "ok" | "insufficient_data";
  avg_shift_seconds: number | null;
  group_avg_shift_seconds: number | null;
  diff_seconds: number | null;
  label: "longer" | "shorter" | "typical" | null;
}

// One side of a shot-attempt-share split (on-ice/off-ice, or with/
// without a linemate) -- metrics/impact.py. attempt_share is the raw
// (unshrunk) share, null when this leg saw zero attempts at all;
// shrunk_attempt_share is always present when the leg itself exists,
// shrunk toward the team's own 5v5 baseline the same way a
// line_effectiveness trio already is.
export interface ShotShareLeg {
  toi_seconds: number;
  attempts_for: number;
  attempts_against: number;
  attempt_share: number | null;
  shrunk_attempt_share: number | null;
}

export interface OnIceImpact {
  status: "ok" | "insufficient_data" | "not_available_for_league";
  games_used: number | null;
  confidence_tier: ConfidenceTier | null;
  on_ice: ShotShareLeg | null;
  off_ice: ShotShareLeg | null;
}

export interface WithWithoutTopLinemate {
  status: "ok" | "insufficient_data" | "not_applicable" | "not_available_for_league";
  games_used: number | null;
  mate_player_id: number | null;
  confidence_tier: ConfidenceTier | null;
  with_mate: ShotShareLeg | null;
  without_mate: ShotShareLeg | null;
}

export interface PlayerImpact {
  on_ice: OnIceImpact;
  with_without_top_linemate: WithWithoutTopLinemate;
}

export interface DeploymentScope {
  role: string | null;
  pp_unit: 1 | 2 | null;
  pk_partner: LinemateEntry | null;
  top_linemates_5v5: LinemateEntry[];
  toi_ev_seconds: number;
  toi_pp_seconds: number;
  toi_pk_seconds: number;
  toi_total_seconds: number;
  shifts: number;
  avg_shift_seconds: number | null;
  shifts_per_game: number | null;
  games_with_shift_data: number;
  game_ids_with_shift_data: number[];
  // Deployment-card new-insights task (2026-12-23): schema_version 22.
  special_teams_rank: SpecialTeamsRank;
  shift_length_vs_group: ShiftLengthVsGroup;
  impact: PlayerImpact;
  // The first/last game DATE actually covered by this scope's games --
  // since_date added alongside the pre-existing through_date in the
  // forward-trio-effectiveness bump (schema_version 16) so a last_n
  // window can be labelled with real dates ("last 5 games with shift
  // data, Nov 12 to Dec 3") instead of a bare count.
  since_date: string | null;
  through_date: string | null;
}

export interface Deployment {
  status: DeploymentStatus;
  games_with_shift_data: number | null;
  games_played: number | null;
  through_date: string | null;
  // The team's actual most recently PLAYED game, regardless of shift
  // coverage (added schema_version 16) -- compare against
  // (season ?? last_n)?.through_date to flag "even though the team's
  // played more recently, the most recent window with shift data runs
  // only through <date>." ISO YYYY-MM-DD strings compare
  // lexicographically the same as chronologically, so a plain `<`
  // works, no date parsing needed.
  latest_game_date: string | null;
  season: DeploymentScope | null;
  last_n: DeploymentScope | null;
}

export interface PlayerDoc {
  schema_version: number;
  league: string;
  season: string;
  player_id: number;
  name: string;
  // Jersey-numbers task (2026-12-23): read from this player's most
  // recent game appearance with this team; null if there's no
  // own_games to read it from (see metrics/player_metrics.py).
  jersey_number: number | null;
  // Bio task (2026-12-23): height/weight/handedness, each
  // independently nullable -- a player whose bio hasn't been fetched
  // yet (see pipeline's metrics/bio.py) has all three null. Rendered
  // in the hero strip via lib/format/bio.ts; a missing piece is
  // omitted, and the whole line is omitted only if all three are null.
  height_in: number | null;
  weight_lb: number | null;
  shoots_catches: "L" | "R" | null;
  team: string;
  position: string;
  position_group: PositionGroup;
  role: Role;
  multi_team_season: boolean;
  games_played_season_all_teams: number;
  games_played_with_team: number;
  meets_min_sample: boolean;
  min_sample: MinSample;
  confidence: Confidence;
  last10_window: Last10Window;
  last10_totals: TotalsEntry;
  season_totals_with_team: TotalsEntry;
  last10_games: GameEntry[];
  // Player-page rebalance task (2026-12-23): the player's FULL season
  // game-by-game log (oldest first), unsliced -- last10_games stays
  // scoped to the league's own rolling-window size (10 for NHL, 3 for
  // PWHL) and is NOT superseded by this field. The game-log section
  // reads this one, showing the most recent 10 always and the rest
  // inside a native <details> (Last10GamesTable.astro).
  season_games: GameEntry[];
  data_source: DataSource;
  generated_at: string;
  stats: StatEntry[];
  style: { season: StyleEntry; last10: StyleEntry };
  headline_form: HeadlineForm | null;
  streaks: Streaks;
  shot_zones: ShotZones;
  shot_summary: ShotSummary;
  deployment: Deployment;
}
