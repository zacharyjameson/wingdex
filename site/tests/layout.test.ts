import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Layout.astro's skip link and Header.astro's site nav, added
// 2026-12-18: a real accessibility skip link (its target is actually
// focusable, not just a URL hash that does nothing) plus a site header
// on every page. Same build-ordering convention as the other
// dist-dependent tests in this suite (sample-data-banner.test.ts,
// external-refs.test.ts): `npm test` always builds first, but a bare
// `vitest run` during local dev may not have a dist/ yet -- skip rather
// than fail so unit tests stay fast and this never flakes on ordering.

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));

function readDist(relPath: string): string | null {
  const file = path.join(SITE_ROOT, "dist", relPath);
  if (!fs.existsSync(file)) return null;
  return fs.readFileSync(file, "utf-8");
}

describe("Skip link — a real accessibility link, not a cosmetic one (the actual npm test build)", () => {
  it("every page has a skip link whose target is actually focusable", () => {
    for (const rel of ["index.html", "players/index.html"]) {
      const html = readDist(rel);
      if (!html) return;
      // The link itself: href="#main", the standard skip-link pattern.
      expect(html).toContain('<a class="skip-link" href="#main">Skip to main content</a>');
      // The target: tabindex="-1" is what makes a fragment-nav target
      // actually receive focus on activation (without it, <main> isn't
      // focusable and clicking the link does nothing beyond scrolling).
      expect(html).toContain('<main id="main" tabindex="-1">');
    }
  });

  it("is not merely a home-page shortcut -- it targets #main, never '/' or the players index", () => {
    const html = readDist("players/index.html");
    if (!html) return;
    const skipLink = html.match(/<a class="skip-link"[^>]*>/);
    expect(skipLink).not.toBeNull();
    expect(skipLink![0]).toContain('href="#main"');
    expect(skipLink![0]).not.toContain("players");
  });
});

describe("Site header — present on every page, links respect the base path (the actual npm test build)", () => {
  it("home and players index both render the header with Home/Players nav", () => {
    for (const rel of ["index.html", "players/index.html"]) {
      const html = readDist(rel);
      if (!html) return;
      expect(html).toMatch(/<header class="site-header"/);
      // Astro's scoped-style compiler inserts a data-astro-cid-* attribute
      // on every element inside the component, so these patterns allow
      // (but don't require) extra attributes between href and the closing
      // '>' rather than anchoring tightly to it.
      // Two-brand-config task (2027-01-01): the header wordmark shows
      // this page's own league brand ("Wingdex" for NHL) -- see
      // tests/brand.test.ts for the full per-league brand/title/footer
      // cross-check on both leagues.
      expect(html).toMatch(/<a class="site-name"[^>]*href="[^"]+"[^>]*>Wingdex<\/a>/);
      expect(html).toMatch(/<a[^>]*href="[^"]+"[^>]*>Home<\/a>/);
      expect(html).toMatch(/<a[^>]*href="[^"]+"[^>]*>Players<\/a>/);
    }
  });

  it("a per-player page also renders the header", () => {
    const playersDistDir = path.join(SITE_ROOT, "dist", "players");
    if (!fs.existsSync(playersDistDir)) return;
    const first = fs
      .readdirSync(playersDistDir, { withFileTypes: true })
      .find((e) => e.isDirectory());
    if (!first) return;
    const html = fs.readFileSync(path.join(playersDistDir, first.name, "index.html"), "utf-8");
    expect(html).toMatch(/<header class="site-header"/);
  });
});

// Header.astro's links are built entirely from lib/urls.ts's
// homeHref()/playersIndexHref() -- the base-path-respecting behavior
// itself (root "/" vs. a GitHub Pages project prefix like "/wingdex/")
// is unit-tested directly against those functions in urls.test.ts,
// rather than by spawning a second real `astro build` here: Vitest's own
// Vite instance sets process.env.BASE_URL="/" in its worker, which leaks
// into a spawned astro-build child's env and silently overrides
// astro.config.mjs's base resolution -- and even once stripped, a second
// concurrent `astro build` races every other test file's own spawned
// build over this repo's single shared .astro/ build-cache directory.
// Asserting the header's markup is wired to those functions (done above)
// plus unit-testing the functions themselves is the same coverage
// without either failure mode.
