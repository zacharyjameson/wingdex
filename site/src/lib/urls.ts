// Centralizes the one path convention used for links between pages, so it
// stays correct whether astro.config.mjs's `base` is "/" (local dev) or a
// GitHub Pages project-site prefix (e.g. "/wingdex/") -- see WINGDEX_BASE_PATH
// in astro.config.mjs. import.meta.env.BASE_URL always ends with a slash.
export function playerHref(playerId: number): string {
  return `${import.meta.env.BASE_URL}players/${playerId}/`;
}

export function playersIndexHref(): string {
  return `${import.meta.env.BASE_URL}players/`;
}

export function homeHref(): string {
  return import.meta.env.BASE_URL;
}
