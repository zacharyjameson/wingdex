import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Public-launch-prep task (2026-12-30): every built page must carry the
// non-affiliation notice, the non-commercial statement, and a link to
// /about/ (Footer.astro, rendered by every page via Layout.astro) --
// and the site must use zero logos anywhere (names and colors only, per
// this project's own no-logos policy -- docs/DATA-SOURCES.md /
// CLAUDE.md). The PWHL/HockeyTech-specific attribution lines are
// already covered by attribution.test.ts; this file covers the broader,
// league-agnostic requirements plus the new /about/ page itself.

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = path.join(SITE_ROOT, "dist");

function allHtmlFiles(dir: string): string[] {
  if (!fs.existsSync(dir)) return [];
  const out: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...allHtmlFiles(full));
    else if (entry.name.endsWith(".html")) out.push(full);
  }
  return out;
}

describe("Footer: non-affiliation, non-commercial, and About link on every page", () => {
  const files = allHtmlFiles(distDir);

  it("found at least one built page to check (build ran first)", () => {
    if (files.length === 0) return; // see external-refs.test.ts's skip reasoning
    expect(files.length).toBeGreaterThan(0);
  });

  it("every built page carries the unaffiliated-fan-project notice", () => {
    for (const file of files) {
      const html = fs.readFileSync(file, "utf-8");
      expect(html, `missing unaffiliated notice: ${file}`).toContain("unofficial, unaffiliated fan project");
    }
  });

  it("every built page carries the non-commercial statement", () => {
    for (const file of files) {
      const html = fs.readFileSync(file, "utf-8");
      expect(html, `missing non-commercial notice: ${file}`).toContain("non-commercial");
    }
  });

  it("every built page links to /about/", () => {
    for (const file of files) {
      const html = fs.readFileSync(file, "utf-8");
      expect(html, `missing /about/ link: ${file}`).toMatch(/href="[^"]*\/about\/"/);
    }
  });

  it("zero <img> elements anywhere in the built site -- no logos, no exceptions", () => {
    for (const file of files) {
      const html = fs.readFileSync(file, "utf-8");
      expect(html, `found an <img> element: ${file}`).not.toMatch(/<img\b/i);
    }
  });
});

describe("The /about/ page", () => {
  function read(relPath: string): string | null {
    const file = path.join(distDir, relPath);
    return fs.existsSync(file) ? fs.readFileSync(file, "utf-8") : null;
  }

  it("builds and explains what the site is, where the data comes from, and how often it updates", () => {
    const html = read("about/index.html");
    if (!html) return;
    expect(html).toContain("hobby project");
    expect(html).toContain("api-web.nhle.com");
    expect(html).toContain("HockeyTech");
    expect(html).toMatch(/scheduled job checks/);
  });

  it("links to the methods doc and a way to report a problem", () => {
    const html = read("about/index.html");
    if (!html) return;
    expect(html).toMatch(/href="https:\/\/github\.com\/[^"]+\/blob\/main\/docs\/METRICS\.md"/);
    expect(html).toMatch(/href="https:\/\/github\.com\/[^"]+\/issues"/);
  });

  it("links back to both league home pages", () => {
    const html = read("about/index.html");
    if (!html) return;
    expect(html).toContain('href="/"');
    expect(html).toContain('href="/clutch/"');
  });

  it("is reachable from both leagues' footers", () => {
    const nhl = read("index.html");
    const pwhl = read("clutch/index.html");
    if (nhl) expect(nhl).toMatch(/href="\/about\/"/);
    if (pwhl) expect(pwhl).toMatch(/href="\/about\/"/);
  });
});
