import type { StyleEntry } from "../../types/player.js";
import type { LabelsDoc } from "../../types/labels.js";

// Style archetypes describe WHAT KIND of game a skater plays (role/
// activity), never how good he is at it -- see docs/METRICS.md "Style
// archetypes" and config/labels.json's descriptions, each of which says this
// explicitly for its own archetype. Goalies never get a style read
// (status "not_applicable" for both season and last10, by construction).
const STATUS_FALLBACK: Record<string, string> = {
  limited_sample: "not enough ice time this season to read a style yet",
  insufficient_games: "not enough games with this team yet to read a style",
  insufficient_window_toi: "not enough ice time in this stretch to read a style",
  no_data: "not enough data to read a style",
  not_applicable: "style is not shown for goalies",
  not_available_for_league: "not available for the PWHL yet (no ice-time data)",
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
