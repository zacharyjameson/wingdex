// Avatar-slot task (2026-12-23): initials for the circular badge next
// to a player's name on his own page -- NOT a photo (see
// PlayerPage.astro's hero-avatar markup; this project never fetches,
// hotlinks, or embeds player photos from any host). First letter of
// the first name token and first letter of the LAST token (handles a
// middle name/suffix like "Jesse Compher" -> "JC", "Brandon Duhaime"
// -> "BD", a single-token name -> that one letter alone, defensively
// -- every real name on file has at least a first + last).
export function playerInitials(name: string): string {
  const tokens = name.trim().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) return "";
  if (tokens.length === 1) return tokens[0]!.charAt(0).toUpperCase();
  const first = tokens[0]!.charAt(0);
  const last = tokens[tokens.length - 1]!.charAt(0);
  return `${first}${last}`.toUpperCase();
}
