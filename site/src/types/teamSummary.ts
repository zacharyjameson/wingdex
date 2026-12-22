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
}
