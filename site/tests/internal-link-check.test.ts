import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Team-home-page task (2026-12-30): a build-time link-check -- every
// internal <a href> found anywhere in the built site must resolve to a
// real page in dist/. Routes moved around this task (the bare league
// route became the Team page, Leaders moved to /leaders/, the sub-nav
// grew a 5th "Players" tab) -- this guards against the exact class of
// bug that kind of move invites: a stale href left pointing at a route
// that no longer exists. Outbound (external) links are a different
// concern, already covered by scripts/check-external-refs.mjs's own
// allowlist check; this test only ever looks at same-origin hrefs.

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = path.join(SITE_ROOT, "dist");

const ANCHOR_HREF_REGEX = /<a\b[^>]*\bhref\s*=\s*["']([^"']+)["'][^>]*>/gi;

function listHtmlFiles(dir: string): string[] {
  if (!fs.existsSync(dir)) return [];
  const out: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...listHtmlFiles(full));
    else if (entry.name.endsWith(".html")) out.push(full);
  }
  return out;
}

/** Same-origin hrefs only -- true for "/", "/players/", "./x", "../x";
 * false for "#frag", "mailto:", "tel:", and any absolute http(s) URL
 * (those are outbound links, covered by check-external-refs.mjs instead). */
function isInternalPageLink(href: string): boolean {
  if (href.startsWith("#")) return false;
  if (href.startsWith("mailto:") || href.startsWith("tel:")) return false;
  if (/^[a-z]+:\/\//i.test(href) || href.startsWith("//")) return false;
  return true;
}

// Base-path task (2026-12-30): a GitHub Pages project-site build sets
// WINGDEX_BASE_PATH (e.g. "/wingdex/" -- see astro.config.mjs), which
// Astro then prefixes onto every generated href. dist/ itself still has
// NO such subdirectory -- dist/players/index.html, never
// dist/wingdex/players/index.html -- base only ever changes what's
// written INTO the HTML, not where the build output lands on disk. So
// this test must strip the same prefix before resolving a captured href
// to a dist/-relative path, or every link breaks (falsely) the moment
// this test runs against a non-default-base build. Reads the identical
// env var astro.config.mjs reads, with the identical default, so the
// two can never disagree about what the current build's base actually is.
const BASE_PATH = process.env.WINGDEX_BASE_PATH ?? "/";

function stripBasePath(href: string): string {
  if (BASE_PATH === "/" || BASE_PATH === "") return href;
  if (href === BASE_PATH) return "/";
  if (href.startsWith(BASE_PATH)) return `/${href.slice(BASE_PATH.length)}`;
  return href;
}

/** "/clutch/players/" -> dist/clutch/players/index.html; "/clutch/players/408/" ->
 * dist/clutch/players/408/index.html; a path with a real file extension (none on
 * this site's internal links today, but kept honest) resolves as-is. The `#frag`
 * part of a same-page link (e.g. "#main") is stripped before resolving, and so is
 * this build's own base path (see stripBasePath above) -- in that order. */
function resolveToDistFile(href: string): string {
  const withoutFragment = href.split("#")[0]!;
  const withoutBase = stripBasePath(withoutFragment);
  const relative = withoutBase.replace(/^\/+/, "");
  if (relative === "") return path.join(distDir, "index.html");
  if (path.extname(relative) !== "") return path.join(distDir, relative);
  if (relative.endsWith("/")) return path.join(distDir, relative, "index.html");
  return path.join(distDir, relative, "index.html");
}

describe("Internal link check — every same-origin <a href> resolves to a real built page", () => {
  it("has no dangling internal links anywhere in the built site", () => {
    const htmlFiles = listHtmlFiles(distDir);
    if (htmlFiles.length === 0) return; // no build in this environment -- see routes.test.ts's same guard
    const broken: Array<{ file: string; href: string }> = [];
    for (const file of htmlFiles) {
      const html = fs.readFileSync(file, "utf-8");
      let match;
      ANCHOR_HREF_REGEX.lastIndex = 0;
      while ((match = ANCHOR_HREF_REGEX.exec(html)) !== null) {
        const href = match[1]!;
        if (!isInternalPageLink(href)) continue;
        // A bare "#main" skip-link target lives on every page already
        // (same-page fragment, no separate file to resolve); anything
        // with a real path before the fragment still needs resolving.
        const withoutFragment = href.split("#")[0]!;
        if (withoutFragment === "") continue;
        const resolved = resolveToDistFile(href);
        if (!fs.existsSync(resolved)) {
          broken.push({ file: path.relative(distDir, file), href });
        }
      }
    }
    expect(broken, JSON.stringify(broken, null, 2)).toEqual([]);
  });
});
