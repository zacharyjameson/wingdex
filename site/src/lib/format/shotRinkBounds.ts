import type { LeagueEntry } from "../../types/leagueCapabilities.js";

export interface RinkBounds {
  xMin: number;
  xMax: number;
  yMin: number;
  yMax: number;
}

// The well-bounded, non-catch-all zone keys (config/leagues.json's
// shot_zones.zones) -- "neutral_other" and "behind_low_wide" each have
// a deliberately wide open-ended edge (the "everywhere else" side of a
// first-match-wins list), which would blow up a plotting box far past
// where real shots actually cluster. Bounds are built from these six
// instead, then padded a little on every side.
const BOUNDED_ZONE_KEYS = ["slot", "high_slot", "left_circle", "right_circle", "left_point", "right_point"];

const PAD_FRACTION = 0.22;

/** The SVG viewBox to plot shots/zones in, derived from this league's
 * own `shot_zones.zones` config (never hardcoded in feet, so this
 * works for any league's own coordinate scale/origin -- e.g. PWHL's
 * shifted-from-zero center ice, see docs/DATA-SOURCES.md 2.12.3).
 * Falls back to a small default box if a league has no shot_zones
 * config at all yet (defensive only -- every league with
 * capabilities.shot_location true has one). */
export function shotRinkBounds(league: LeagueEntry): RinkBounds {
  const zones = league.shot_zones?.zones.filter((z) => BOUNDED_ZONE_KEYS.includes(z.key)) ?? [];
  if (zones.length === 0) {
    return { xMin: -10, xMax: 10, yMin: -10, yMax: 10 };
  }
  const xMin = Math.min(...zones.map((z) => z.x_min));
  const xMax = Math.max(...zones.map((z) => z.x_max));
  const yMin = Math.min(...zones.map((z) => z.y_min));
  const yMax = Math.max(...zones.map((z) => z.y_max));
  const xPad = (xMax - xMin) * PAD_FRACTION;
  const yPad = (yMax - yMin) * PAD_FRACTION;
  return { xMin: xMin - xPad, xMax: xMax + xPad, yMin: yMin - yPad, yMax: yMax + yPad };
}
