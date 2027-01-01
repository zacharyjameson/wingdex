// Two-brand-config task (2027-01-01): the site's on-page brand now
// varies by league -- "Wingdex" for the NHL side, "ClutchStack" for the
// PWHL (Clutch) side -- two on-page views of the same one unofficial,
// non-commercial fan project. This replaces the old single,
// league-agnostic SITE_NAME/SITE_TAGLINE constants (site/src/config/
// site.ts, removed this task): that file's own comment already said
// "A rename is then a one-line change" -- now it's a one-line CONFIG
// edit (config/leagues.json's per-league `brand` block), not even a
// code change.
//
// The repo name and GitHub Pages URL path are a SEPARATE, project-wide
// concept (config/leagues.json's top-level `project_slug`, always
// "wingdex" regardless of which league's brand is showing) -- this
// module has nothing to do with that; see astro.config.mjs's
// WINGDEX_BASE_PATH for where the URL path actually comes from.
//
// Deliberately reads the already-published, already-validated
// data/league_capabilities.json (via loadLeagueCapabilities/
// leagueEntry) rather than a second config file of its own -- brand
// copy is hand-maintained, per-league config exactly like every other
// field on a league's entry (capabilities, position_groups, ...), so
// it belongs on the same document, not a new one.
import { leagueEntry } from "./data/loadLeagueCapabilities.js";
import type { LeagueBrand } from "../types/leagueCapabilities.js";
import type { League } from "./paths.js";

export function brandFor(league: League): LeagueBrand {
  return leagueEntry(league).brand;
}
