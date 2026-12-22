/** 0.1765 -> "17.7%" -- a plain percentage display, one decimal place.
 * Distinct from toi.ts's formatSavePct (the conventional no-leading-
 * zero ".894" hockey save-percentage format): shot-zone shares and
 * shooting percentages read more plainly as an ordinary percent. */
export function formatPercent(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}
