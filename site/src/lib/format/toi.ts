/** Seconds -> "MM:SS", e.g. 1191.875 -> "19:52". Used for ice-time
 * leaders on the home page and anywhere else a raw TOI-in-seconds value
 * (the pipeline's own unit -- see docs/DATA-SOURCES.md) needs a
 * human-readable clock format. Display formatting is a SITE concern by
 * design (the pipeline/site boundary contract never pre-formats a
 * number) -- see lib/paths.ts's module comment. */
export function formatToiPerGame(seconds: number): string {
  const totalSeconds = Math.round(seconds);
  const minutes = Math.floor(totalSeconds / 60);
  const secs = totalSeconds % 60;
  return `${minutes}:${String(secs).padStart(2, "0")}`;
}

/** 0.89373 -> ".894" -- the conventional hockey save-percentage format
 * (three digits, no leading zero). */
export function formatSavePct(value: number): string {
  return value.toFixed(3).replace(/^0\./, ".");
}
