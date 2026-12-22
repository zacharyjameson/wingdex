// Mirrors data/schema/player_metrics.schema.json. Kept as plain types (no
// runtime logic) -- ajv is what actually enforces the shape at build time;
// these types just give the templates type-checking against that same
// shape. If the schema changes, update this file and bump
// SUPPORTED_SCHEMA_VERSION in lib/schemaVersion.ts in the same commit.

export type PositionGroup = "forward" | "defense" | "goalie";
export type Role = "skater" | "goalie";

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
export type StatStatus = "ranked" | "limited_sample" | "unranked" | "no_data";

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

export interface PlayerDoc {
  schema_version: number;
  league: string;
  season: string;
  player_id: number;
  name: string;
  team: string;
  position: string;
  position_group: PositionGroup;
  role: Role;
  multi_team_season: boolean;
  games_played_season_all_teams: number;
  games_played_with_team: number;
  meets_min_sample: boolean;
  min_sample: MinSample;
  last10_window: Last10Window;
  last10_totals: TotalsEntry;
  season_totals_with_team: TotalsEntry;
  last10_games: GameEntry[];
  data_source: DataSource;
  generated_at: string;
  stats: StatEntry[];
  style: { season: StyleEntry; last10: StyleEntry };
  headline_form: HeadlineForm | null;
  streaks: Streaks;
}
