// Percentile -> plain-language tier, for display on the player page only.
//
// This mirrors pipeline/wingdex_pipeline/inspect.py's PERCENTILE_TIERS,
// whose own comment says these boundaries are "a judgment call... treat
// them as provisional, not a design decision for the eventual Phase 3
// site." This is that site decision: reusing the same wording and
// boundaries rather than inventing a second, different vocabulary for the
// same number, but living here as a SITE convention, not part of the
// pipeline's data contract (the schema only ever stores the numeric
// percentile -- see player_metrics.schema.json's `percentile` field).
// A teaching note for the plain-language label itself: a percentile says
// WHERE a player sits among position peers this season, as a share (70th
// percentile = at or above about 70% of qualifying peers) -- it says
// nothing about how big the real gap is.
const PERCENTILE_TIERS: Array<[threshold: number, label: string]> = [
  [90, "elite"],
  [70, "above average"],
  [30, "average"],
  [10, "below average"],
];
const BELOW_LOWEST_TIER_LABEL = "well below average";

export function percentileTierLabel(percentile: number): string {
  for (const [threshold, label] of PERCENTILE_TIERS) {
    if (percentile >= threshold) return label;
  }
  return BELOW_LOWEST_TIER_LABEL;
}

/**
 * Percentile -> the nearest 5, clamped to [0, 100] -- the bar-fill width
 * for a percentile bar (StatRow.astro, StyleBars.astro). This site's CSP
 * is `style-src 'self'` with no 'unsafe-inline' and no hash/nonce
 * support for inline style ATTRIBUTES, so a dynamic `style="width: X%"`
 * would be silently dropped by a browser actually enforcing that policy
 * -- a real visual bug, not a theoretical one. Rounding to the nearest 5
 * instead lets the bar use one of 21 precomputed, same-origin CSS
 * classes (.pbar-w-0 .. .pbar-w-100 in global.css) -- no inline style,
 * no JS. The EXACT percentile is still always shown as text next to the
 * bar; this rounding only ever affects the bar's own visual width.
 */
export function percentileBarStep(percentile: number): number {
  const clamped = Math.max(0, Math.min(100, percentile));
  return Math.round(clamped / 5) * 5;
}

/**
 * Percentile -> the nearest 10, clamped to [0, 100] -- which of 11
 * precomputed "cool (low) to red (high)" fill-color classes
 * (.pbar-color-0 .. .pbar-color-100 in global.css) a percentile bar
 * uses, Baseball-Savant style. Same CSP reasoning as percentileBarStep
 * above: no inline style, same-origin classes only. Coarser than the
 * width step (nearest 10 vs nearest 5) since 21 extra color classes
 * would be overkill for what's meant to read as a quick "cool/warm"
 * glance, not a precise gradient position -- the exact number is still
 * always shown as text alongside the bar.
 */
export function percentileColorStep(percentile: number): number {
  const clamped = Math.max(0, Math.min(100, percentile));
  return Math.round(clamped / 10) * 10;
}

/** e.g. 83.3 -> "83rd" -- used alongside the tier label ("83rd pct, above average"). */
export function ordinal(n: number): string {
  const rounded = Math.round(n);
  const mod100 = rounded % 100;
  if (mod100 >= 11 && mod100 <= 13) return `${rounded}th`;
  switch (rounded % 10) {
    case 1:
      return `${rounded}st`;
    case 2:
      return `${rounded}nd`;
    case 3:
      return `${rounded}rd`;
    default:
      return `${rounded}th`;
  }
}
