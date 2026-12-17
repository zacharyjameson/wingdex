// @ts-check
import { defineConfig } from "astro/config";

// GitHub Pages project sites are served from /<repo-name>/, not /. This is
// the only piece of config that needs to differ between a local build and
// the eventual Pages deploy (Phase 4) -- kept as a plain env var rather than
// a hardcoded repo name so this file never needs editing when that lands.
// Example for a project site: WINGDEX_BASE_PATH=/wingdex/
const base = process.env.WINGDEX_BASE_PATH ?? "/";

export default defineConfig({
  base,
  trailingSlash: "always",
  // No UI framework integration on purpose (see README "Run the site
  // locally" -- Phase 3 ships zero client-side JS; every page is plain
  // server-rendered-at-build-time HTML).
  integrations: [],
  build: {
    // Astro's default ("auto") inlines small bundles of page CSS as a
    // <style> tag directly in the HTML -- which the site's strict CSP
    // (style-src 'self', deliberately with NO 'unsafe-inline' -- see
    // Layout.astro) would then actually block in a real browser: the page
    // would render unstyled, not a theoretical risk. Forcing "never" keeps
    // every stylesheet an external, same-origin <link>, so style-src
    // 'self' is both strict and actually works.
    inlineStylesheets: "never",
  },
});
