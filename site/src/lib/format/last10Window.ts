import type { Last10Window } from "../../types/player.js";

// Teaching note (shown once, on the player page): "last 10 games" always
// means THIS PLAYER's own last up-to-10 games with this team -- never
// the team's last 10 calendar games, which could include games he
// missed (healthy scratch, injury, call-up). A short season so far (a
// recent call-up, early in the year, or simply not many games ingested
// yet) can genuinely have fewer than 10 games in the window -- this is
// shown explicitly rather than silently implied.

/** "2026-12-12" -> "Dec 12, 2026". Parsed as UTC explicitly (appending
 * T00:00:00Z) so this never shifts a day depending on the machine's
 * local timezone -- the pipeline's game_date is already a plain
 * calendar date, not a timestamp. Exported for the last-10-games
 * game-by-game table (Last10GamesTable.astro), which formats each
 * row's own date the same way this module already formats the window's
 * start/end dates. */
export function formatDate(isoDate: string): string {
  const date = new Date(`${isoDate}T00:00:00Z`);
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
}

/** e.g. "Dec 12, 2026" (single game) or "Dec 3–Dec 12, 2026" (a real
 * range) -- null when there's no window at all (zero games). */
export function formatWindowDateRange(window: Last10Window): string | null {
  if (window.start_date === null || window.end_date === null) return null;
  if (window.start_date === window.end_date) return formatDate(window.start_date);
  return `${formatDate(window.start_date)}–${formatDate(window.end_date)}`;
}

/** The explicit "N games in window" sentence the owner asked for, always
 * naming the count and the date range, and saying plainly when it's not
 * yet a full 10-game look. */
export function describeLast10Window(window: Last10Window): string {
  const dateRange = formatWindowDateRange(window);
  const gameWord = window.games_count === 1 ? "game" : "games";
  const countText = `${window.games_count} ${gameWord} in window`;
  if (dateRange === null) {
    return `${countText} (no games with this team yet this season).`;
  }
  const fullness = window.is_full_window ? "" : " -- not yet a full 10-game look";
  return `${countText}, ${dateRange}${fullness}.`;
}
