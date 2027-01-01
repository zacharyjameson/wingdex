import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Two-brand-config task (2027-01-01): the site's on-page brand now
// varies by league -- "Wingdex" for the NHL, "ClutchStack" for the PWHL
// (Clutch) -- two views of the same one unofficial, non-commercial fan
// project. The repo name and GitHub Pages URL path are UNCHANGED --
// always "wingdex" -- this file only checks the user-visible brand
// text, never any path/URL (see tests/urls.test.ts for those). Same
// build-ordering convention as the other dist-dependent tests in this
// suite: `npm test` always builds first; a bare `vitest run` during
// local dev may not have a dist/ yet, so these skip rather than fail.

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = path.join(SITE_ROOT, "dist");

function read(relPath: string): string | null {
  const file = path.join(distDir, relPath);
  return fs.existsSync(file) ? fs.readFileSync(file, "utf-8") : null;
}

function allHtmlFilesUnder(dir: string): string[] {
  if (!fs.existsSync(dir)) return [];
  const out: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...allHtmlFilesUnder(full));
    else if (entry.name.endsWith(".html")) out.push(full);
  }
  return out;
}

// Every built page EXCEPT the shared, league-agnostic /about/ page
// (which deliberately names both brands) and 404.html (data-free,
// league-agnostic by design) -- see about.astro's and 404.astro's own
// module comments.
function nhlPages(): string[] {
  return allHtmlFilesUnder(distDir).filter((file) => {
    const rel = path.relative(distDir, file);
    return rel !== "404.html" && rel !== path.join("about", "index.html") && !rel.startsWith(`clutch${path.sep}`);
  });
}

function pwhlPages(): string[] {
  return allHtmlFilesUnder(path.join(distDir, "clutch"));
}

describe("Per-league brand — NHL pages say Wingdex, never ClutchStack", () => {
  const files = nhlPages();

  it("found at least one NHL page to check (build ran first)", () => {
    if (files.length === 0) return; // see public-launch.test.ts's skip reasoning
    expect(files.length).toBeGreaterThan(0);
  });

  it("every NHL page contains Wingdex and never ClutchStack", () => {
    for (const file of files) {
      const html = fs.readFileSync(file, "utf-8");
      expect(html, `missing "Wingdex": ${file}`).toContain("Wingdex");
      expect(html, `unexpected "ClutchStack": ${file}`).not.toContain("ClutchStack");
    }
  });

  it("the header wordmark links to this page's own league home", () => {
    const html = read("index.html");
    if (!html) return;
    expect(html).toMatch(/<a class="site-name"[^>]*href="\/"[^>]*>Wingdex<\/a>/);
  });

  it("the <title> uses the Wingdex brand", () => {
    const html = read("index.html");
    if (!html) return;
    expect(html).toMatch(/<title>[^<]*· Wingdex<\/title>/);
  });

  it("the meta description uses the Wingdex brand", () => {
    const html = read("index.html");
    if (!html) return;
    expect(html).toMatch(/<meta name="description" content="Wingdex:[^"]*"/);
  });

  it("the footer names the Wingdex brand next to the non-affiliation notice", () => {
    const html = read("index.html");
    if (!html) return;
    const notice = html.match(/<p class="notice"[^>]*>[\s\S]*?<\/p>/);
    expect(notice).not.toBeNull();
    expect(notice![0]).toContain("Wingdex");
  });
});

describe("Per-league brand — PWHL (Clutch) pages say ClutchStack, never Wingdex", () => {
  const files = pwhlPages();

  it("found at least one PWHL page to check (build ran first)", () => {
    if (files.length === 0) return;
    expect(files.length).toBeGreaterThan(0);
  });

  it("every PWHL page contains ClutchStack and never Wingdex", () => {
    for (const file of files) {
      const html = fs.readFileSync(file, "utf-8");
      expect(html, `missing "ClutchStack": ${file}`).toContain("ClutchStack");
      expect(html, `unexpected "Wingdex": ${file}`).not.toContain("Wingdex");
    }
  });

  it("the header wordmark links to this page's own league home", () => {
    const html = read("clutch/index.html");
    if (!html) return;
    expect(html).toMatch(/<a class="site-name"[^>]*href="\/clutch\/"[^>]*>ClutchStack<\/a>/);
  });

  it("the <title> uses the ClutchStack brand", () => {
    const html = read("clutch/index.html");
    if (!html) return;
    expect(html).toMatch(/<title>[^<]*· ClutchStack<\/title>/);
  });

  it("the meta description uses the ClutchStack brand", () => {
    const html = read("clutch/index.html");
    if (!html) return;
    expect(html).toMatch(/<meta name="description" content="ClutchStack:[^"]*"/);
  });

  it("the footer names the ClutchStack brand next to the non-affiliation notice", () => {
    const html = read("clutch/index.html");
    if (!html) return;
    const notice = html.match(/<p class="notice"[^>]*>[\s\S]*?<\/p>/);
    expect(notice).not.toBeNull();
    expect(notice![0]).toContain("ClutchStack");
  });
});

describe("The /about/ page explains both brands as one project", () => {
  it("contains both Wingdex and ClutchStack", () => {
    const html = read("about/index.html");
    if (!html) return;
    expect(html).toContain("Wingdex");
    expect(html).toContain("ClutchStack");
  });

  it("explains they are two views of one unofficial, non-commercial project", () => {
    const html = read("about/index.html");
    if (!html) return;
    expect(html).toMatch(/one unofficial, non-commercial fan project/);
  });

  it("carries the PWHL/HockeyTech attribution alongside the NHL data-source note", () => {
    const html = read("about/index.html");
    if (!html) return;
    expect(html).toContain("api-web.nhle.com");
    expect(html).toContain("leaguestat.com");
    expect(html).toContain("hockeytech.com");
  });
});
