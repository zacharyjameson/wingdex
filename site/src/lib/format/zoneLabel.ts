import type { LeagueEntry } from "../../types/leagueCapabilities.js";

/** Raw stored zone key (e.g. "slot", "left_circle" -- see
 * metrics/shots.py's zone_for) -> the text the site shows. The mapping
 * lives in config/leagues.json's per-league `shot_zones.zones` (same
 * convention as positionLabel.ts's `config/labels.json` `positions`
 * lookup), republished verbatim to data/league_capabilities.json. Falls
 * back to the raw key if it's ever missing from that list (a config/
 * data mismatch), so a display quirk never becomes a build failure. */
export function zoneLabel(zoneKey: string, league: LeagueEntry): string {
  const match = league.shot_zones?.zones.find((z) => z.key === zoneKey);
  return match ? match.label : zoneKey;
}
