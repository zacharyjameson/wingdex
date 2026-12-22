// Confidence-tier display helpers (schema v13, early-read percentiles
// via statistical shrinkage -- see
// pipeline/wingdex_pipeline/metrics/confidence.py and
// pipeline/wingdex_pipeline/metrics/shrinkage.py). A rankable stat's
// percentile, and a skater's style read, now show from a player's
// first game on, built from a shrunk estimate below the role's full
// sample -- confidence_tier says how much to trust the number:
//
// - "established": a full sample. The number is the real, unshrunk
//   rate ranked against the real pool, exactly as it always was before
//   this feature existed.
// - "settling" / "early_read": built from shrinkage (blending this
//   player's own small sample with his position's average, weighted
//   more toward the average the smaller the sample -- the same idea as
//   "regression to the mean"). Shown with a badge so it's never
//   mistaken for an established read.
// - "insufficient": not even an early read -- no percentile/style
//   shown at all.
// - "not_applicable": no confidence concept applies (a goalie has no
//   style, or this league doesn't support style/rankable stats at all).
import type { ConfidenceTier } from "../../types/player.js";
import type { ConfidenceLabelTier, LabelsDoc } from "../../types/labels.js";

/**
 * The confidence badge's visible text, e.g. "Early read (2 GP)" or
 * "Settling (6 GP)" -- the bare label comes from config/labels.json's
 * `confidence` block; the site appends the games-played count itself
 * (that config text stays count-agnostic, the same convention
 * form.last10's label already uses for its window-size suffix -- see
 * labels.schema.json's own `form` description). Returns null for
 * "established" and "not_applicable": an established read shows no
 * badge at all (same as before this feature existed), and
 * "not_applicable" has nothing to disclose (no style/percentile exists
 * for this role/league in the first place).
 */
export function confidenceBadgeText(
  tier: ConfidenceTier,
  gamesPlayed: number,
  labels: LabelsDoc,
): string | null {
  if (tier === "established" || tier === "not_applicable") return null;
  const tagText = labels.confidence[tier as ConfidenceLabelTier];
  return `${tagText.label} (${gamesPlayed} GP)`;
}

/** Full explanatory text for the badge's tooltip/info icon. */
export function confidenceTierDescription(tier: ConfidenceTier, labels: LabelsDoc): string | null {
  if (tier === "not_applicable") return null;
  return labels.confidence[tier as ConfidenceLabelTier].description;
}

/**
 * Whether a percentile bar should render in the lighter/hatched style
 * (see global.css's `.pbar-hatched`) -- any tier built from shrinkage,
 * not a full sample.
 */
export function isShrunkTier(tier: ConfidenceTier): boolean {
  return tier === "settling" || tier === "early_read";
}
