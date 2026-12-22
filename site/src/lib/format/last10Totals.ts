import type { GameEntry, Last10Window, Role, TotalsEntry } from "../../types/player.js";
import type { Last10TableLabels } from "../../types/labels.js";
import { formatSavePct, formatToiPerGame } from "./toi.js";
import { countWithUnit } from "./pluralize.js";

// Which TotalsEntry/GameEntry columns to show for each role, in display
// order -- matches the owner's requested column set exactly:
//   Skaters: games, goals, assists, points, shots, hits, blocked shots,
//            plus/minus, pim, average TOI per game.
//   Goalies: games, shots against, saves, goals against, save
//            percentage, TOI.
// The OTHER role's fields are always null on a given doc (see
// player_metrics.schema.json's totals_entry/game_entry) -- this list is
// what decides which columns actually get a <th>/<td>, not a filter
// over non-null values.
export const SKATER_TOTALS_COLUMNS: readonly (keyof TotalsEntry)[] = [
  "games",
  "goals",
  "assists",
  "points",
  "shots",
  "hits",
  "blocked_shots",
  "plus_minus",
  "pim",
  "avg_toi_seconds",
];

export const GOALIE_TOTALS_COLUMNS: readonly (keyof TotalsEntry)[] = [
  "games",
  "shots_against",
  "saves",
  "goals_against",
  "save_pct",
  "avg_toi_seconds",
];

// The subset of GameEntry keys that are actual stat columns -- excludes
// game_id/game_date/opponent/home_away, which the game-by-game table
// renders as its own separate, non-generic leading columns (see
// Last10GamesTable.astro), not through labels.last10_table.columns
// (whose key set matches this narrower type, not all of GameEntry).
type GameStatKey = Exclude<keyof GameEntry, "game_id" | "game_date" | "opponent" | "home_away">;

// Same column set as the totals tables, minus "games" (each row of the
// game-by-game table already IS one game) -- toi_seconds instead of
// avg_toi_seconds, since this is that one game's own ice time, not a
// mean over several.
export const SKATER_GAME_COLUMNS: readonly GameStatKey[] = [
  "goals",
  "assists",
  "points",
  "shots",
  "hits",
  "blocked_shots",
  "plus_minus",
  "pim",
  "toi_seconds",
];

export const GOALIE_GAME_COLUMNS: readonly GameStatKey[] = [
  "shots_against",
  "saves",
  "goals_against",
  "save_pct",
  "toi_seconds",
];

export function totalsColumnsFor(role: Role): readonly (keyof TotalsEntry)[] {
  return role === "skater" ? SKATER_TOTALS_COLUMNS : GOALIE_TOTALS_COLUMNS;
}

export function gameColumnsFor(role: Role): readonly GameStatKey[] {
  return role === "skater" ? SKATER_GAME_COLUMNS : GOALIE_GAME_COLUMNS;
}

/** Column header text for either table. `toi_seconds` (the
 * game-by-game table's single-game ice time) has no entry of its own
 * in config/labels.json's `columns` -- it shares `avg_toi_seconds`'s
 * label ("TOI"), since both are the same concept (ice time) and which
 * table/row it's in already makes clear whether it's a per-game total
 * or a mean across the window. */
export function columnLabel(key: GameStatKey | keyof TotalsEntry, columns: Last10TableLabels["columns"]): string {
  const lookupKey = key === "toi_seconds" ? "avg_toi_seconds" : key;
  return columns[lookupKey as keyof Last10TableLabels["columns"]];
}

/** -2 -> "-2", 0 -> "0", 3 -> "+3" -- the conventional hockey plus/minus
 * display (explicit sign on a positive or zero value, never a bare
 * number that could be misread as "minus three point oh"). */
export function formatPlusMinus(value: number): string {
  if (value > 0) return `+${value}`;
  return String(value);
}

/** Renders one totals-table or game-table cell value. `null` always
 * means "not applicable to this role" here (see TotalsEntry/GameEntry) --
 * shown as an em dash, same convention StatRow already uses for a
 * missing season_value. */
export function formatStatValue(key: string, value: number | null): string {
  if (value === null) return "—";
  if (key === "avg_toi_seconds" || key === "toi_seconds") return formatToiPerGame(value);
  if (key === "save_pct") return formatSavePct(value);
  if (key === "plus_minus") return formatPlusMinus(value);
  return String(value);
}

/** "Last 10 games (Nov 25–Dec 15, 2026)" once a player has a full
 * window with this team (10 games for NHL, 3 for PWHL -- read straight
 * off `window.games_count` itself once it's full, never a hardcoded
 * "10"), or the honest "7 games (Nov 1–Dec 7, 2026)" below that --
 * never implies a full-window look he hasn't actually had yet. See
 * last10Window.ts's formatWindowDateRange. */
export function lastNGamesHeading(window: Last10Window, dateRange: string | null): string {
  const countLabel = window.is_full_window
    ? `Last ${countWithUnit(window.games_count, "game")}`
    : countWithUnit(window.games_count, "game");
  return dateRange ? `${countLabel} (${dateRange})` : `${countLabel} (no games with this team yet this season)`;
}

/** The rolling-window row's own label: `configuredLabel` (the caller's
 * own "Last N" text, sized to THIS LEAGUE's configured window -- see
 * lib/format/windowLabel.ts -- never a hardcoded "Last 10") once a
 * player actually has a full window, or the honest "Last N" below that
 * -- a row claiming the full configured label next to fewer games of
 * data would overstate the window the same way the heading itself must
 * not. */
export function last10RowLabel(window: Last10Window, configuredLabel: string): string {
  if (window.is_full_window) return configuredLabel;
  return `Last ${countWithUnit(window.games_count, "game")}`;
}
