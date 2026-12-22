// "Last 10 games" (NHL) / "Last 3 games" (PWHL) -- the plain, league-
// configured rolling-window label used as a section heading or a form
// chip's scope tag, driven by config/leagues.json's window_games (via
// data/league_capabilities.json) rather than a hardcoded "10" anywhere
// in a template. Distinct from lib/format/last10Totals.ts's
// lastNGamesHeading/last10RowLabel, which describe THIS PLAYER's own
// actual window (which can be honestly shorter than the full configured
// size early in his run with the team) -- this is the generic label for
// a spot with no player-specific shortfall to report (a section
// heading, a form chip's scope tag), so it's always the full configured
// size.
import { leagueEntry } from "../data/loadLeagueCapabilities.js";
import type { League } from "../paths.js";

/** "Last 10 games" / "Last 3 games". */
export function windowGamesLabel(league: League): string {
  return `Last ${leagueEntry(league).window_games} games`;
}

/** "last 10" / "last 3" -- paired with "season" next to a form chip
 * (FormChip.astro's scopeLabel). */
export function windowGamesScopeLabel(league: League): string {
  return `last ${leagueEntry(league).window_games}`;
}
