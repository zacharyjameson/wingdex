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

export function homeHref(league: League = "nhl"): string {
  return `${import.meta.env.BASE_URL}${leaguePrefix(league)}`;
}

// Home-page-as-three-sub-pages task (2026-12-23): the former single home
// page (leaders + lines + trending, all on one page) is now three real
// routes under the same league prefix -- homeHref() stays the Leaders
// page (so every existing link to "the home page" keeps working
// unchanged), with linesHref/trendingHref as its siblings. See
// components/HomeSubNav.astro for the tab strip that links all three.
export function linesHref(league: League = "nhl"): string {
  return `${import.meta.env.BASE_URL}${leaguePrefix(league)}lines/`;
}

export function trendingHref(league: League = "nhl"): string {
  return `${import.meta.env.BASE_URL}${leaguePrefix(league)}trending/`;
}
