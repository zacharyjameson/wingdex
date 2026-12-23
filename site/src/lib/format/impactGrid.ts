import type { DeploymentLabels } from "../../types/labels.js";
import type { LinemateEntry, ShiftLengthVsGroup, WithWithoutTopLinemate } from "../../types/player.js";

/**
 * Deployment-card new-insights task (2026-12-23): small pure
 * formatting helpers for the compact stat grid (DeploymentScopeBlock.
 * astro) -- pulled out of the template so the percentage-rounding and
 * null-handling logic (easy to get subtly wrong, e.g. a "0%" shown for
 * "no attempts at all" instead of an honest "--") has real unit tests,
 * same as every other display-text helper in lib/format/.
 */

/**
 * A shrunk attempt share (a fraction in [0, 1]) as a whole-number
 * percent string, or "--" when that leg saw zero attempts total (share
 * is null -- nothing to divide, never shown as a misleading "0%").
 */
export function formatShotSharePct(share: number | null): string {
  return share === null ? "—" : String(Math.round(share * 100));
}

/**
 * Which comparison phrase (already reading naturally before "his
 * group's ...average", e.g. "longer than his group's 46s average" or
 * "about the same as his group's 46s average") matches this
 * shift_length_vs_group's own label. "typical" deliberately has no
 * "than" of its own -- see config/labels.json's shift_length_*_word
 * keys and DeploymentScopeBlock.astro's own note on why this can't be
 * one shared "{comparison} than" template.
 */
export function shiftLengthComparisonPhrase(
  label: ShiftLengthVsGroup["label"],
  t: Pick<DeploymentLabels, "shift_length_longer_word" | "shift_length_shorter_word" | "shift_length_typical_word">,
): string {
  if (label === "longer") return t.shift_length_longer_word;
  if (label === "shorter") return t.shift_length_shorter_word;
  return t.shift_length_typical_word;
}

/**
 * The with/without-top-linemate cell's own heading, e.g. "With vs.
 * without M. Seider (D)" -- or, when this player has no top linemate
 * at all this scope (mate_player_id null), the template's own
 * "{mate_name}" placeholder (and the single leading space in front of
 * it) is dropped rather than left as a literal "with vs. without ".
 */
export function withWithoutHeading(
  mateName: string | null,
  template: DeploymentLabels["with_without_label_template"],
): string {
  return mateName ? template.replace("{mate_name}", mateName) : template.replace(" {mate_name}", "");
}

/**
 * Resolves a with/without block's own mate_player_id back to its
 * display LinemateEntry from this SAME scope's top_linemates_5v5 (the
 * entry mate_player_id always originates from, per metrics/impact.py's
 * wiring in player_metrics.py) -- null if there's no mate at all, or
 * (defensively) if the id somehow isn't in that list.
 */
export function findTopMate(
  withoutTop: WithWithoutTopLinemate,
  topLinemates5v5: LinemateEntry[],
): LinemateEntry | null {
  if (withoutTop.mate_player_id === null) return null;
  return topLinemates5v5.find((m) => m.player_id === withoutTop.mate_player_id) ?? null;
}
