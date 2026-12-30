// Mirrors data/schema/team_record.schema.json (the published
// data/<league>/<team>/team_record.json). Team-home-page task
// (2026-12-30) -- see lib/data/loadTeamRecord.ts.

import type { DataSource } from "./player.js";

export interface SplitRecord {
  wins: number;
  losses: number;
  ot_losses: number;
}

export interface RankOf {
  value: number;
  of: number;
  name: string | null;
  // PWHL points-rule fix (2026-12-30): set only when this team is tied
  // with one or more others on every tiebreak criterion the pipeline
  // can compute -- `value` is then a shared competition rank (two teams
  // both at 1, next at 3), never an arbitrarily broken tie. Always
  // absent/undefined for NHL.
  tie_note?: string | null;
}

export interface TeamStandingsRow {
  team: string;
  name: string;
  is_tracked_team: boolean;
  conference: string | null;
  division: string | null;
  games_played: number;
  wins: number;
  losses: number;
  ot_losses: number | null;
  shootout_losses: number | null;
  // PWHL points-rule fix (2026-12-30): overtime-or-shootout wins,
  // combined into one count -- PWHL only (the league's own public
  // record format is the four-number RW-OTW-OTL-RL); always
  // null/undefined for NHL. Not the same thing as `wins`, which is the
  // TOTAL win count (regulation + ot_wins) for both leagues.
  ot_wins?: number | null;
  points: number;
  points_pct: number;
  regulation_wins: number | null;
  goals_for: number;
  goals_against: number;
  goal_differential: number;
  last_10: SplitRecord;
  streak: { code: "W" | "L" | "OT" | null; count: number };
  home: SplitRecord;
  away: SplitRecord;
  rank: {
    division?: RankOf | null;
    conference?: RankOf | null;
    wildcard?: RankOf | null;
    league: RankOf;
  };
}

export interface StandingsTable {
  // "division" for NHL (the tracked team's own division); "league" for
  // PWHL (the full single-league table -- no division layer). PWHL rows
  // DO each carry a real `conference` name (docs/DATA-SOURCES.md 2.17) --
  // the site filters this full table down to the tracked team's own
  // conference for the compact view, same way it already filters the
  // roster by position group elsewhere; that's a display filter on
  // already-computed rows, not new stat logic.
  scope: "division" | "league";
  rows: TeamStandingsRow[];
}

export interface TeamVitalStat {
  key: string;
  label: string;
  value: number;
  higher_is_better: boolean;
  rank: RankOf;
}

export interface TeamVitals {
  available: boolean;
  unavailable_reason: string | null;
  stats: TeamVitalStat[];
}

export interface GameResult {
  game_id: number;
  date: string;
  opponent: string;
  home_away: "home" | "away";
  team_score: number;
  opponent_score: number;
  result: "W" | "L" | "OTL";
}

export interface UpcomingGame {
  game_id: number;
  date: string;
  opponent: string;
  home_away: "home" | "away";
}

// PWHL points-rule fix (2026-12-30): a completed game whose finish type
// (regulation/overtime/shootout) couldn't be determined from the source
// feed -- excluded from every team's record rather than guessed at.
// Always [] for NHL.
export interface ExcludedGame {
  game_id: number;
  date: string;
  home: string;
  away: string;
  reason: string;
}

export interface TeamRecordDoc {
  league: string;
  team: string;
  season: string;
  generated_at: string;
  data_source: DataSource;
  as_of: string;
  team_record: TeamStandingsRow;
  standings_table: StandingsTable;
  team_vitals: TeamVitals;
  recent_results: GameResult[];
  upcoming_games: UpcomingGame[];
  excluded_games: ExcludedGame[];
}
