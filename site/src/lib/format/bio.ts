import type { Role } from "../../types/player.js";

/**
 * Bio task (2026-12-23): the hero-strip bio line, e.g. `6'0" - 185 lb
 * - Shoots L`. Each of height/weight/shoots_catches is independently
 * nullable (a player whose bio hasn't been fetched yet -- see
 * pipeline's metrics/bio.py for why this converges over several
 * nightly runs rather than all at once); this joins whichever pieces
 * are present with " - " and omits any that are missing. Returns null
 * (render nothing) only when ALL THREE are missing.
 */
export function formatBioLine(
  heightIn: number | null,
  weightLb: number | null,
  shootsCatches: "L" | "R" | null,
  role: Role,
): string | null {
  const parts: string[] = [];
  const height = formatHeight(heightIn);
  if (height !== null) parts.push(height);
  if (weightLb !== null) parts.push(`${weightLb} lb`);
  const handedness = formatHandedness(shootsCatches, role);
  if (handedness !== null) parts.push(handedness);
  if (parts.length === 0) return null;
  return parts.join(" \u2013 ");
}

function formatHeight(heightIn: number | null): string | null {
  if (heightIn === null) return null;
  const feet = Math.floor(heightIn / 12);
  const inches = heightIn % 12;
  return `${feet}'${inches}"`;
}

function formatHandedness(shootsCatches: "L" | "R" | null, role: Role): string | null {
  if (shootsCatches === null) return null;
  const verb = role === "goalie" ? "Catches" : "Shoots";
  return `${verb} ${shootsCatches}`;
}
