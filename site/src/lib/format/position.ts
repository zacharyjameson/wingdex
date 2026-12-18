import type { PositionLabels } from "../../types/labels.js";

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
