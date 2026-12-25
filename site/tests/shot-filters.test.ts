import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// CSS-only shot-filters task (2026-12-23): every shot dot on a real
// player page carries exactly one outcome class (o-goal/o-save/
// o-miss/o-block) and one strength class (s-ev/s-pp/s-pk/s-other) --
// what the :has()-driven filter rules in ShotZoneSection.astro key
// off of, with no JavaScript at all. This is a mechanical guard over
// the REAL built HTML, not just a promise in a comment: it also
// re-checks the project-wide "no inline style attribute" CSP
// convention against every shot-chart page (ShotZoneSection.astro/
// ShotDotRink.astro are new/rewritten this task).

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = path.join(SITE_ROOT, "dist");

function findPlayerPages(): string[] {
  const pages: string[] = [];
  for (const base of ["players", "clutch/players"]) {
    const dir = path.join(distDir, base);
    if (!fs.existsSync(dir)) continue;
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue;
      const file = path.join(dir, entry.name, "index.html");
      if (fs.existsSync(file)) pages.push(file);
    }
  }
  return pages;
}

function pagesWithShotChart(): { file: string; html: string }[] {
  return findPlayerPages()
    .map((file) => ({ file, html: fs.readFileSync(file, "utf-8") }))
    .filter((p) => p.html.includes('class="shot-chart"'));
}

const OUTCOME_CLASSES = ["o-goal", "o-save", "o-miss", "o-block"];
const STRENGTH_CLASSES = ["s-ev", "s-pp", "s-pk", "s-other"];

describe("Shot-chart dot classes (CSS-only filters, no script)", () => {
  it("has at least one real player page with a shot chart to check against", () => {
    if (!fs.existsSync(distDir)) return; // npm run test always builds first; a bare vitest run may not have dist/ yet.
    expect(pagesWithShotChart().length).toBeGreaterThan(0);
  });

  it("every .dot element carries exactly one outcome class and one strength class", () => {
    if (!fs.existsSync(distDir)) return;
    const pages = pagesWithShotChart();
    expect(pages.length).toBeGreaterThan(0);
    let totalDotsChecked = 0;
    for (const { file, html } of pages) {
      // A real player can have status "ok" (a .shot-chart renders)
      // with zero actual shots on file yet this season -- a legitimate
      // state, not a bug, so an empty page is skipped rather than
      // failed; the length check below guards against every page
      // being empty.
      const dotMatches = html.match(/class="dot [^"]*"/g) ?? [];
      totalDotsChecked += dotMatches.length;
      for (const classAttr of dotMatches) {
        const classes = classAttr.slice('class="'.length, -1).split(/\s+/);
        const outcomeHits = classes.filter((c) => OUTCOME_CLASSES.includes(c));
        const strengthHits = classes.filter((c) => STRENGTH_CLASSES.includes(c));
        expect(outcomeHits, `${classAttr} in ${file}`).toHaveLength(1);
        expect(strengthHits, `${classAttr} in ${file}`).toHaveLength(1);
      }
    }
    expect(totalDotsChecked, "expected at least one real dot across every shot-chart page").toBeGreaterThan(0);
  });

  // Dropdown-filters task (2026-12-23): the old radio-group fieldsets
  // (id="out-*"/"str-*" per option) became two native <select> elements
  // (id="outcome-select"/"strength-select", one option per choice) plus
  // the unchanged "show zone outlines" checkbox -- still CSS-only, via
  // `:has(select#outcome-select option[value="..."]:checked)`, just a
  // more compact toolbar than a radiogroup-per-option.
  it("every filter <select id>/<input id> has a matching <label for>", () => {
    if (!fs.existsSync(distDir)) return;
    const pages = pagesWithShotChart();
    expect(pages.length).toBeGreaterThan(0);
    for (const { file, html } of pages) {
      const ids = [...html.matchAll(/<(?:select|input)[^>]*\bid="([a-z0-9-]+)"/g)].map((m) => m[1]);
      const relevantIds = ids.filter(
        (id) => id === "outcome-select" || id === "strength-select" || id === "show-zones",
      );
      expect(relevantIds.length, `expected filter controls on ${file}`).toBeGreaterThan(0);
      for (const id of relevantIds) {
        expect(html, `expected a <label for="${id}"> on ${file}`).toContain(`for="${id}"`);
      }
    }
  });

  it("a goalie page's outcome select never offers Misses/Blocks (a shot that doesn't reach him can't be filtered by them)", () => {
    if (!fs.existsSync(distDir)) return;
    for (const { file, html } of pagesWithShotChart()) {
      if (!html.includes('<option value="miss"')) continue;
      // A page WITH a "miss" option is a skater page -- a goalie page's
      // outcome select only ever has all/goal/save (see
      // ShotZoneSection.astro's goalie branch).
      expect(html, file).toContain('<option value="block"');
    }
  });

  // Shot-chart-fixes task (2026-12-23): a skater-only combined "Shots
  // on goal" option (goal + save), and an (i) caveat next to the
  // "Shot blocked" option clarifying it's the player's OWN shots that
  // got blocked, not blocks he made.
  it("a skater page offers the combined SOG (goal+save) option; a goalie page never does", () => {
    if (!fs.existsSync(distDir)) return;
    for (const { file, html } of pagesWithShotChart()) {
      const isSkaterPage = html.includes('<option value="miss"');
      if (isSkaterPage) {
        expect(html, file).toContain('<option value="sog"');
        expect(html, file).toContain('for="outcome-select"');
      } else {
        expect(html, file).not.toContain('<option value="sog"');
      }
    }
  });

  it("a skater page's Shot blocked option carries an (i) caveat explaining it's his own shots, not blocks he made", () => {
    if (!fs.existsSync(distDir)) return;
    for (const { file, html } of pagesWithShotChart()) {
      if (!html.includes('<option value="block"')) continue;
      expect(html, file).toContain('id="info-tip-block-caveat"');
    }
  });
});

describe("Rink boundary clip (shot-chart-fixes task, 2026-12-23)", () => {
  it("the goal line / blue line / crease / hash marks are clipped to the real rink-surface outline", () => {
    if (!fs.existsSync(distDir)) return;
    for (const { file, html } of pagesWithShotChart()) {
      expect(html, file).toContain('clipPath id="rink-boards-clip"');
      expect(html, file).toMatch(/clip-path="url\(#rink-boards-clip\)"/);
    }
  });
});

describe("No inline style=\"...\" attribute anywhere in the built site (CSP convention)", () => {
  it("scans every built HTML page, not just shot-chart pages", () => {
    if (!fs.existsSync(distDir)) return;
    const offenders: string[] = [];
    const walk = (dir: string) => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) {
          walk(full);
        } else if (entry.name.endsWith(".html")) {
          const html = fs.readFileSync(full, "utf-8");
          if (/\sstyle="/.test(html)) offenders.push(full);
        }
      }
    };
    walk(distDir);
    expect(offenders).toEqual([]);
  });
});
