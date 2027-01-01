// @ts-check
import { defineConfig } from "astro/config";

// GitHub Pages project sites are served from /<repo-name>/, not /. This is
// one of two pieces of config that need to differ between a local build and
// the real Pages deploy -- both kept as plain env vars rather than hardcoded
// values so this file never needs editing if the repo is ever renamed or
// moved. `.github/workflows/nightly.yml` sets both from GitHub's own
// GITHUB_REPOSITORY/GITHUB_REPOSITORY_OWNER env vars at build time, not
// hardcoded in the workflow either.
// Example for a project site: WINGDEX_BASE_PATH=/wingdex/
const base = process.env.WINGDEX_BASE_PATH ?? "/";

// Astro's `site` config is used for absolute-URL generation (canonical
// links, a future sitemap/robots.txt, Open Graph tags) -- nothing in this
// codebase currently reads `Astro.site` (confirmed by grep: zero call
// sites), but it costs nothing to set correctly now rather than needing a
// second pass later. No trailing slash (Astro appends `base`, which
// already starts and ends with "/", when resolving an absolute URL).
const site = process.env.WINGDEX_SITE_URL ?? "http://localhost:4321";

export default defineConfig({
  site,
  base,
  trailingSlash: "always",
  // No UI framework integration on purpose (see README.md "Run it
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
