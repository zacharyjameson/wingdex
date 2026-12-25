// Point streaks (Phase A): pure display-text helpers for
// PlayerDoc.streaks (player page) and TeamSummaryDoc.active_point_streaks
// (home page) -- no stat logic here, see
// pipeline/wingdex_pipeline/metrics/streaks.py for how these numbers are
// computed. A point streak only ever counts games the player APPEARED
// IN with at least one point; a missed game neither extends nor breaks
// it (see docs/METRICS.md "Point streaks").
import type {
  CurrentPointlessStreak,
  CurrentPointStreak,
  LongestPointStreak,
  Streaks,
} from "../../types/player.js";
import type { ActivePointStreakEntry } from "../../types/teamSummary.js";
import type { League } from "../paths.js";
import { formatDate } from "./last10Window.js";
import { countWithUnit } from "./pluralize.js";
import { resolvePronouns } from "./pronouns.js";

/** "4 games: 3 G, 3 A (6 pts), since Nov 5, 2026." or "No active point
 * streak -- his/her last game with this team had no point." when games
 * is 0 (`league` picks the right pronoun -- see pronouns.ts). Callers
 * that already label this fact (e.g. StreaksBlock.astro's "Current:"
 * heading) get a plain sentence back, not a redundantly double-labeled
 * one. */
export function describeCurrentPointStreak(streak: CurrentPointStreak, league: League): string {
  if (streak.games === 0 || streak.start_date === null) {
    return resolvePronouns("No active point streak -- {his} last game with this team had no point.", league);
  }
  return (
    `${countWithUnit(streak.games, "game")}: ${streak.goals} G, ` +
    `${streak.assists} A (${countWithUnit(streak.points, "pt", "pts")}), since ${formatDate(streak.start_date)}.`
  );
}

/** "7 games, Nov 1–Nov 7, 2026." or "No point streak yet this season."
 * when games is 0. Callers that already label this fact (e.g.
 * StreaksBlock.astro's "Longest this season:" heading) get a plain
 * sentence back, not a redundantly-prefixed one. */
export function describeLongestPointStreak(streak: LongestPointStreak): string {
  if (streak.games === 0 || streak.start_date === null || streak.end_date === null) {
    return "No point streak yet this season.";
  }
  const range =
    streak.start_date === streak.end_date
      ? formatDate(streak.start_date)
      : `${formatDate(streak.start_date)}–${formatDate(streak.end_date)}`;
  return `${countWithUnit(streak.games, "game")}, ${range}.`;
}

/** "Currently on a 3-game stretch without a point." or null when he's
 * not currently pointless (i.e. his active streak is the point one).
 * "game" stays singular here regardless of count -- it's a hyphenated
 * compound adjective ("a 3-game stretch", like "a 3-game winning
 * streak"), not a standalone count noun (contrast countWithUnit(), used
 * for "4 games:" elsewhere in this file). */
export function describeCurrentPointlessStreak(streak: CurrentPointlessStreak): string | null {
  if (streak.games === 0) return null;
  return `Currently on a ${streak.games}-game stretch without a point.`;
}

/** True only when there's an actual point streak to show at all --
 * `streaks.status === "not_applicable"` (goalies) never renders this
 * section. */
export function hasStreaksToShow(streaks: Streaks): boolean {
  return streaks.status === "ok";
}

/** Home page "Active point streaks" list row value, e.g. "7 games,".
 * Trailing comma by design -- paired with activePointStreakSecondaryNote
 * below to read as one sentence: "7 games, 5 G 6 A (11 pts)". */
export function activePointStreakDisplayValue(entry: ActivePointStreakEntry): string {
  return `${countWithUnit(entry.games, "game")},`;
}

/** Home page "Active point streaks" list row secondary note, e.g.
 * "5 G 6 A (11 pts)". */
export function activePointStreakSecondaryNote(entry: ActivePointStreakEntry): string {
  return `${entry.goals} G ${entry.assists} A (${countWithUnit(entry.points, "pt", "pts")})`;
}
