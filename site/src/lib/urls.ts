// Centralizes the one path convention used for links between pages, so it
// stays correct whether astro.config.mjs's `base` is "/" (local dev) or a
// GitHub Pages project-site prefix (e.g. "/wingdex/") -- see WINGDEX_BASE_PATH
// in astro.config.mjs. import.meta.env.BASE_URL always ends with a slash.
//
// Phase C: the NHL (Red Wings) keeps the original un-prefixed routes
// (/, /players/, /players/<id>/) so no existing link anywhere on the
// already-shipped site changes; the PWHL (Detroit Clutch) lives under an
// extra /clutch/ path segment (/clutch/, /clutch/players/,
// /clutch/players/<id>/) -- see docs/ARCHITECTURE.md "Routes". Every
// function here takes an explicit `league` so a caller can never forget
// the segment; "nhl" is the default so the many already-working
// NHL-only call sites don't all need an edit just to keep compiling.
import type { League } from "./paths.js";

function leaguePrefix(league: League): string {
  return league === "pwhl" ? "clutch/" : "";
}

export function playerHref(playerId: number, league: League = "nhl"): string {
  return `${import.meta.env.BASE_URL}${leaguePrefix(league)}players/${playerId}/`;
}

export function playersIndexHref(league: League = "nhl"): string {
  return `${import.meta.env.BASE_URL}${leaguePrefix(league)}players/`;
}

// Team-home-page task (2026-12-30): homeHref() is now the TEAM page (team
// record/standings/vitals/recent+upcoming games), not Leaders -- the
// former player-leaders page that used to live at the bare league route
// moved to its own "/leaders/" route (leadersHref, below) so a reader
// lands on "how's the team doing" first, then drills into player stats.
// See components/pages/TeamHomePage.astro and docs/ARCHITECTURE.md
// "Routes".
export function homeHref(league: League = "nhl"): string {
  return `${import.meta.env.BASE_URL}${leaguePrefix(league)}`;
}

// Team-home-page task (2026-12-30): the player-leaders page's own route,
// now that the bare league route (homeHref) is the team page instead.
export function leadersHref(league: League = "nhl"): string {
  return `${import.meta.env.BASE_URL}${leaguePrefix(league)}leaders/`;
}

// Home-page-as-three-sub-pages task (2026-12-23): the former single home
// page (leaders + lines + trending, all on one page) is now three real
// routes under the same league prefix; team-home-page task (2026-12-30)
// added a fourth (the team page, at homeHref) and folded the players
// index into the same sub-nav as a fifth tab. See components/
// HomeSubNav.astro for the tab strip that links all five.
export function linesHref(league: League = "nhl"): string {
  return `${import.meta.env.BASE_URL}${leaguePrefix(league)}lines/`;
}

export function trendingHref(league: League = "nhl"): string {
  return `${import.meta.env.BASE_URL}${leaguePrefix(league)}trending/`;
}

// Public-launch-prep task (2026-12-30): the About page is about the
// SITE, not a particular league's stats, so it's a single shared route
// with no /clutch/ counterpart -- deliberately takes no `league` param
// (every caller, from either league's footer, links to the same page).
export function aboutHref(): string {
  return `${import.meta.env.BASE_URL}about/`;
}
