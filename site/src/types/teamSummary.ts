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
}
