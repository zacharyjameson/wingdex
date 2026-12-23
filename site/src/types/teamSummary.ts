// Mirrors data/schema/team_summary.schema.json (the published
// data/<league>/<team>/team_summary.json). Added 2026-12-17, replacing
// the removed lines.yml/LinesDoc -- see lib/data/loadTeamSummary.ts.

import type { ConfidenceTier, DataSource } from "./player.js";

export interface SkaterLeaderEntry {
  player_id: number;
  name: string;
  position: string;
  value: number;
  games_played: number;
}

export interface HitsLeaderEntry extends SkaterLeaderEntry {
  per_game: number | null;
}

export interface GoalieLeaderEntry {
  player_id: number;
  name: string;
  position: string;
  value: number;
  games_played: number;
  shots_against: number;
  gaa: number | null;
  // This goalie's own confidence.season.tier (see player.ts), echoed
  // here so the home page can show a small-sample badge instead of the
  // old shots-against floor hiding him entirely (removed schema v13 --
  // see pipeline/wingdex_pipeline/metrics/team_summary.py).
  confidence_tier: ConfidenceTier;
}

export interface Leaders {
  points: SkaterLeaderEntry[];
  goals: SkaterLeaderEntry[];
  assists: SkaterLeaderEntry[];
  ice_time: SkaterLeaderEntry[];
  hits: HitsLeaderEntry[];
  // Every goalie who has appeared (games_played >= 1) -- no shots-
  // against floor as of schema v13, and not capped at 5 like the other
  // lists (an NHL/PWHL roster only ever carries 2-3 goalies). Sorted by
  // save_pct (value) descending.
  save_pct: GoalieLeaderEntry[];
}

export type FormScope = "last10" | "season";
export type FormTag = "on_fire" | "ice_cold";

export interface FormHighlightEntry {
  player_id: number;
  name: string;
  position: string;
  role: "skater" | "goalie";
  scope: FormScope;
  tag: FormTag;
  stat_key: string;
  stat_label: string;
}

export interface FormHighlights {
  heating_up: FormHighlightEntry[];
  cooling_off: FormHighlightEntry[];
  standout_season: FormHighlightEntry[];
  down_year: FormHighlightEntry[];
}

// Phase A, point streaks: top 5 (or fewer) skaters by CURRENT point
// streak length, floored at this league's streak_form.show_streak_min_games
// -- a direct read of each player doc's already-computed
// streaks.current_point_streak (pipeline/wingdex_pipeline/metrics/streaks.py).
export interface ActivePointStreakEntry {
  player_id: number;
  name: string;
  position: string;
  games: number;
  goals: number;
  assists: number;
  points: number;
  start_date: string | null;
}

// Phase 3 (linemates/lines, 2026-12-22, see metrics/lines.py).
export interface LinePlayerEntry {
  player_id: number;
  name: string | null;
  position: string | null;
}

export interface LinesScope {
  games_with_shift_data: number;
  games_played: number;
  // The first/last game DATE actually covered by this scope's games
  // (shift-data-having games only) -- since_date added alongside the
  // pre-existing through_date in the forward-trio-effectiveness bump
  // (schema_version 16) so a last_n window can be labelled with real
  // dates ("last 5 games with shift data, Nov 12 to Dec 3") instead of
  // a bare count.
  since_date: string | null;
  through_date: string | null;
  forward_lines: LinePlayerEntry[][];
  defense_pairs: LinePlayerEntry[][];
  pp_units: LinePlayerEntry[][];
}

// "ok" is real data; "not_available_for_league" is a league whose
// capabilities.deployment is false; "no_games_with_shift_data" is a
// league that supports deployment but has zero games with shift data
// on disk yet. ALWAYS render season.games_with_shift_data/
// games_played/through_date when status is "ok" -- "based on N of M
// games with shift data, through <date>" -- never imply these are
// tonight's or the season's full lines (see
// docs/DATA-SOURCES.md 1.10.5 on NHL's real, scattered coverage gaps).
export type LinesStatus = "ok" | "not_available_for_league" | "no_games_with_shift_data";

export interface Lines {
  status: LinesStatus;
  season: LinesScope | null;
  last_n: LinesScope | null;
  window_games: number;
  // The team's actual most recently PLAYED game, regardless of shift
  // coverage (added schema_version 16) -- compare against
  // (season ?? last_n)?.through_date to flag "even though the team's
  // played more recently, the most recent window with shift data runs
  // only through <date>." ISO YYYY-MM-DD strings compare lexicographically
  // the same as chronologically, so a plain `<` works, no date parsing
  // needed.
  latest_game_date: string | null;
}

// One forward trio's shot-attempt-share effectiveness, shrunk toward
// the team's own 5v5 baseline (see pipeline/wingdex_pipeline/metrics/
// line_effectiveness.py's module docstring for the full method).
// goals_for/goals_against are shown for context but NEVER used to
// rank -- shrunk_attempt_share is the ranking key. confidence_tier
// reuses the same early_read/settling/established vocabulary as
// everywhere else on this site, but tiered against THIS feature's own
// exposure unit (shared trio minutes), never a per-player pool.
export type LineEffectivenessStyle =
  | "drives_offense"
  | "suppresses_chances"
  | "two_way"
  | "getting_outshot"
  | "balanced";

export interface TrioEffectivenessEntry {
  players: LinePlayerEntry[];
  shared_ev_seconds: number;
  games_together: number;
  confidence_tier: ConfidenceTier;
  style: LineEffectivenessStyle;
  attempts_for: number;
  attempts_against: number;
  attempts_for_per_60: number | null;
  attempts_against_per_60: number | null;
  attempt_share: number | null;
  shrunk_attempts_for_per_60: number;
  shrunk_attempts_against_per_60: number;
  shrunk_attempt_share: number | null;
  on_goal_for: number;
  on_goal_against: number;
  on_goal_for_per_60: number | null;
  on_goal_against_per_60: number | null;
  missed_for: number;
  missed_against: number;
  blocked_for: number;
  blocked_against: number;
  // Null (never a false zero) for a league with no zone/orientation
  // data at all (PWHL as of 2026-12-23 -- capabilities.shot_location
  // is false there even though capabilities.line_effectiveness is
  // now true) -- see LineEffectivenessCard.astro, which hides this
  // row entirely rather than showing an empty "— / —".
  slot_for: number | null;
  slot_against: number | null;
  slot_for_per_60: number | null;
  slot_against_per_60: number | null;
  goals_for: number;
  goals_against: number;
}

// "ok" is real data; "not_available_for_league" is a league whose
// capabilities.line_effectiveness is false (PWHL -- no shot-event
// data on disk at all, not merely a proxy situation);
// "insufficient_shared_ice_time" is a league that supports this
// feature but fewer than two forward trios cleared
// min_shared_toi_minutes over the qualifying games -- render an honest
// "not enough shared ice time yet" state, never a ranking built from
// noise.
export type LineEffectivenessStatus = "ok" | "not_available_for_league" | "insufficient_shared_ice_time";

export interface LineEffectiveness {
  status: LineEffectivenessStatus;
  // Games with BOTH shift data AND shot-event data on disk -- the cut
  // this feature actually qualifies games on, which can differ from
  // Lines.season.games_with_shift_data (that one only requires shift
  // data).
  games_with_shift_and_shot_data: number;
  games_played: number;
  since_date: string | null;
  through_date: string | null;
  min_shared_toi_minutes: number;
  baseline_attempts_for_per_60: number | null;
  baseline_attempts_against_per_60: number | null;
  baseline_attempt_share: number | null;
  most_effective: TrioEffectivenessEntry | null;
  least_effective: TrioEffectivenessEntry | null;
}

export interface TeamSummaryDoc {
  schema_version: number;
  league: string;
  team: string;
  season: string;
  data_source: DataSource;
  generated_at: string;
  // The EFFECTIVE floor actually applied to the skater leader lists
  // (points/goals/assists/ice_time/hits) -- min(config/leagues.json's
  // configured, full-season-sized floor, team_games_played below), not
  // always the raw configured number. See
  // pipeline/wingdex_pipeline/metrics/team_summary.py's module
  // docstring, "Skater leader floor, scaled early in a season."
  min_games_played_for_leaders: number | null;
  // How many games this team has itself played (ingested) so far this
  // season -- the denominator used to scale min_games_played_for_leaders
  // down early in a season, and shown on the home page as a "Based on N
  // games" note next to the Leaders header.
  team_games_played: number;
  leaders: Leaders;
  form: FormHighlights;
  active_point_streaks: ActivePointStreakEntry[];
  lines: Lines;
  line_effectiveness: LineEffectiveness;
}
