import type { StyleEntry } from "../../types/player.js";
import type { LabelsDoc } from "../../types/labels.js";

// Style archetypes describe WHAT KIND of game a skater plays (role/
// activity), never how good he is at it -- see docs/METRICS.md "Style
// archetypes" and config/labels.json's descriptions, each of which says this
// explicitly for its own archetype. Goalies never get a style read
// (status "not_applicable" for both season and last10, by construction).
const STATUS_FALLBACK: Record<string, string> = {
  // Schema v13 (early-read shrinkage): these two now mean "below even
  // the small early-read floor" (config/leagues.json's early_read
  // block), not "below a full season/window" -- a style read shows
  // from game 1 on now, see metrics/style.py's module docstring.
  limited_sample: "too few games yet to read even an early style",
  insufficient_games: "no games with this team yet to read a style",
  insufficient_window_toi: "too few games in this stretch to read even an early style",
  no_data: "not enough data to read a style",
  not_applicable: "style is not shown for goalies",
  // Reached only for a league whose capabilities.style is false (no
  // per-game skater ice time at all) -- PWHL has real per-game TOI now
  // (gameshifts) and so style:true, making this effectively unreachable
  // for PWHL today. Kept league-neutral rather than naming a specific
  // league, since the actual cause (no per-game ice time) could apply
  // to any future league this site adds.
  not_available_for_league: "not available for this league yet (no per-game ice-time data)",
};

export interface ResolvedStyle {
  active: boolean;
  label: string;
  description: string | null;
}

export function resolveStyle(style: StyleEntry, labels: LabelsDoc): ResolvedStyle {
  if (style.status === "ok" && style.archetype) {
    const tagText = labels.style[style.archetype];
    return { active: true, label: style.label ?? tagText.label, description: tagText.description };
  }
  return { active: false, label: STATUS_FALLBACK[style.status] ?? "style unavailable", description: null };
}
