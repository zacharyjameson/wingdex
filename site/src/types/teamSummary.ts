// Mirrors data/schema/team_summary.schema.json (the published
// data/<league>/<team>/team_summary.json). Added 2026-12-17, replacing
// the removed lines.yml/LinesDoc -- see lib/data/loadTeamSummary.ts.

import type { DataSource } from "./player.js";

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
}

export interface SavePctLeaders {
  min_shots_against: number | null;
  entries: GoalieLeaderEntry[];
}

export interface Leaders {
  points: SkaterLeaderEntry[];
  goals: SkaterLeaderEntry[];
  assists: SkaterLeaderEntry[];
  ice_time: SkaterLeaderEntry[];
  hits: HitsLeaderEntry[];
  save_pct: SavePctLeaders;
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
  min_games_played_for_leaders: number | null;
  leaders: Leaders;
  form: FormHighlights;
  active_point_streaks: ActivePointStreakEntry[];
}
