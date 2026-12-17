import type { PlayerDoc } from "../../types/player.js";

/** Latest generated_at across all player docs -- the footer's "data last updated" timestamp. */
export function latestGeneratedAt(players: PlayerDoc[]): string | null {
  if (players.length === 0) return null;
  return players.reduce((latest, p) => (p.generated_at > latest ? p.generated_at : latest), players[0]!.generated_at);
}
