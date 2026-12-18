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
  | "not_applicable";

export interface FormEntry {
  status: FormStatus;
  tag: "on_fire" | "ice_cold" | null;
  label: string | null;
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
  | "not_applicable";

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
  | "career_baseline_unavailable";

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
  data_source: DataSource;
  generated_at: string;
  stats: StatEntry[];
  style: { season: StyleEntry; last10: StyleEntry };
  headline_form: HeadlineForm | null;
}
