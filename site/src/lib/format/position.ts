import type { PositionLabels } from "../../types/labels.js";
import type { LeagueEntry } from "../../types/leagueCapabilities.js";

/** Raw stored position code (C/L/R/D/G, as the pipeline writes it and as
 * percentile pools group on -- see player_metrics.schema.json's
 * `position` field) -> the text the site shows. Today this only
 * expands wingers (L -> "LW", R -> "RW"); C/D/G pass through unchanged.
 * The mapping itself lives in config/labels.json's `positions` section
 * (republished to data/labels.json), not here, so copy can be tuned
 * without a code change -- this function is just the lookup, with a
 * safe fallback (the raw code itself) if an unrecognized code ever
 * shows up, so a display quirk never becomes a build failure. */
export function positionLabel(code: string, labels: { positions: PositionLabels }): string {
  if (code === "C" || code === "L" || code === "R" || code === "D" || code === "G") {
    return labels.positions[code];
  }
  return code;
}

/** Team-themes task (2026-12-23): which color group a position pill
 * belongs to -- "forward" (the neutral, default --chip-bg pill) or
 * "defense"/"goalie" (the --accent-2 secondary-accent pill, global.css's
 * `.pos-pill[data-pos-group]` rule -- see that file's team-themes
 * comment: accent-2 is "borders, badges, goalie/defense-group chips").
 * Reads the real per-league position_groups from league_capabilities.json
 * rather than hardcoding a code list, since NHL (C/L/R, D) and PWHL
 * (C/LW/RW, LD/RD) use different raw codes for the same two groups. */
export function positionPillGroup(
  code: string,
  groups: LeagueEntry["position_groups"],
): "forward" | "defense" | "goalie" {
  if (groups.goalie.includes(code)) return "goalie";
  if (groups.defense.includes(code)) return "defense";
  return "forward";
}
