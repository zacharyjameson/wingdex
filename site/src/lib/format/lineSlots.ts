// Line display order and positions (Task 4, 2026-12-23): metrics/
// lines.py's cluster_into_units orders units by 5v5 ice time (L1 is
// the highest-TOI trio, etc.) but never reorders the PLAYERS WITHIN a
// unit -- that order is whatever order aggregate_games/cluster_into_units
// happened to produce (not meaningful to a reader). This module decides
// a real left-to-right display order (LW-C-RW for a forward trio, LD-RD
// for a defense pair) purely from each player's own already-stored
// `position` string, with an explicit, documented fallback for the real
// case where that can't be done cleanly, rather than silently guessing.
import type { LinePlayerEntry } from "../../types/teamSummary.js";

export interface SlottedUnit {
  players: LinePlayerEntry[];
  // True when this unit's real position codes didn't cleanly resolve
  // to one player per slot (no center, two players on the same side,
  // an unrecognized code) -- the site shows a "flexible positions"
  // note instead of implying a clean read the data doesn't support.
  // Deliberately NOT set just because a league's position codes carry
  // no left/right information at all for this group (NHL's bare "D",
  // with no stored handedness) -- that's a data-model limitation, not
  // a real per-pair ambiguity, so it stays unflagged (see
  // orderDefensePair).
  flexible: boolean;
}

type Slot = "left" | "center" | "right" | "unknown";

// Two SEPARATE functions, not one shared one, and deliberately so: a
// forward trio's slots only ever accept forward-group codes (C/L/LW/
// R/RW), a defense pair's only ever accept defense-group codes (LD/
// RD) -- a defenseman's code must never satisfy a forward "winger"
// slot just because it happens to end in the same letter (e.g. "RD"
// contains "R", but is NOT a right wing). This matters even with
// metrics/lines.py's own per-game position filtering (the real
// Borgiel-bug fix) already keeping a defenseman's ice time out of the
// forward pool -- this is defense-in-depth on the display side, so a
// mixed-position unit is flagged `flexible` rather than silently
// treated as clean.
function forwardSlotFor(position: string | null): Slot {
  if (!position) return "unknown";
  const p = position.toUpperCase();
  if (p === "C") return "center";
  if (p === "L" || p === "LW") return "left";
  if (p === "R" || p === "RW") return "right";
  return "unknown";
}

function defenseSlotFor(position: string | null): Slot {
  if (!position) return "unknown";
  const p = position.toUpperCase();
  if (p === "LD") return "left";
  if (p === "RD") return "right";
  return "unknown";
}

/** Orders a forward trio LW-C-RW when exactly one player maps to each
 * of the three slots -- the clean, unambiguous case. Any other shape
 * (no center, two wingers on the same side, a position code that
 * doesn't map to a known slot) keeps the trio in its original
 * (clustering) order and sets `flexible: true`, per the brief's "flag
 * rather than silently mislabel" rule.
 */
export function orderForwardLine(players: LinePlayerEntry[]): SlottedUnit {
  if (players.length !== 3) return { players, flexible: true };
  const slots = players.map((p) => forwardSlotFor(p.position));
  const centers = slots.filter((s) => s === "center").length;
  const lefts = slots.filter((s) => s === "left").length;
  const rights = slots.filter((s) => s === "right").length;
  if (centers === 1 && lefts === 1 && rights === 1) {
    return {
      players: [players[slots.indexOf("left")], players[slots.indexOf("center")], players[slots.indexOf("right")]],
      flexible: false,
    };
  }
  return { players, flexible: true };
}

/** Orders a defense pair LD-RD when exactly one player maps to each
 * side. NHL's defense positions carry no stored handedness at all
 * (every NHL defenseman is just "D") -- that case is a data-model
 * limitation, not a real ambiguity, so it's left in clustering order
 * WITHOUT setting `flexible` (nothing was actually unresolvable, there
 * was simply nothing to resolve). `flexible` is reserved for a league
 * that DOES carry side information (PWHL's LD/RD) when it still
 * doesn't resolve cleanly -- e.g. two RDs paired together.
 */
export function orderDefensePair(players: LinePlayerEntry[]): SlottedUnit {
  if (players.length !== 2) return { players, flexible: true };
  const slots = players.map((p) => defenseSlotFor(p.position));
  const lefts = slots.filter((s) => s === "left").length;
  const rights = slots.filter((s) => s === "right").length;
  if (lefts === 1 && rights === 1) {
    return { players: [players[slots.indexOf("left")], players[slots.indexOf("right")]], flexible: false };
  }
  const hasAnySideInfo = slots.some((s) => s === "left" || s === "right");
  return { players, flexible: hasAnySideInfo };
}
