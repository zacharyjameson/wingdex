// Team-home-page task (2026-12-30): a team vital's rank ("5th of 32") ->
// a plain-language tier (top/middle/bottom third of the league) plus a
// CSS class, used by TeamHomePage.astro's vitals grid. Rank coloring is
// NEVER the only signal -- every tier also gets its own text label, per
// this site's existing "color is never the only signal" rule (see
// global.css's .chip comment) and the project's accessibility bar
// (contrast.test.ts already checks every other colored state the same
// way).
//
// `ordinal` is re-exported from percentileTier.ts rather than
// duplicated -- "5th of 32" uses the exact same suffix logic as "83rd
// percentile."
export { ordinal } from "./percentileTier.js";

export type RankTier = "top" | "middle" | "bottom";

const TIER_LABELS: Record<RankTier, string> = {
  top: "Top third of the league",
  middle: "Middle third of the league",
  bottom: "Bottom third of the league",
};

/**
 * 1-based `value` among `of` teams -> which third it falls in. Boundaries
 * split the league into three roughly equal groups (top third at or
 * above the 2/3 mark counting down from 1st, bottom third at or below
 * the 1/3 mark) -- a plain tertile split, not a statistical judgment
 * call the way the style/form thresholds elsewhere on this site are.
 */
export function rankTier(value: number, of: number): RankTier {
  if (of <= 0) return "middle";
  if (value <= of / 3) return "top";
  if (value > (2 * of) / 3) return "bottom";
  return "middle";
}

export function rankTierLabel(tier: RankTier): string {
  return TIER_LABELS[tier];
}
