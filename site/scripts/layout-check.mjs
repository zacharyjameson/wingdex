#!/usr/bin/env node
// Dev-only layout-defect checker (layout-defects task, 2026-12-23). NOT
// part of `npm test`/`npm run build` -- it drives a real headless
// Chromium against the already-built `dist/` via `playwright-core`
// (already present transitively, via the `@playwright/test`
// devDependency -- nothing new installed for this). Never shipped: not
// imported by anything the site serves, not referenced by any CI step
// yet (Phase 4/nightly automation is still open, see CLAUDE.md).
//
// Five checks, run against a fixed page list (both leagues' home
// sub-pages, players list, one skater, one goalie) at two widths
// (1440, 375):
//
//   1. Card vertical overflow   -- a .card's content taller than its
//      own box (scrollHeight > clientHeight) -- the "nested scroll /
//      dead space" family of bug this session fixed on StatsTable.
//   2. Horizontal page scroll   -- NOT the naive
//      `document.documentElement.scrollWidth > clientWidth` check.
//      That metric has a confirmed, harmless false positive on this
//      site already: InfoIcon's `.info-tip` tooltip is
//      `left:50%; transform:translateX(-50%)` and sits in the DOM at
//      its full width even while `visibility:hidden; opacity:0` in its
//      default (non-hover/non-focus) state -- a real layout box that
//      contributes to `scrollWidth`, but renders zero visible pixels
//      and is never reachable by a real scroll interaction (confirmed
//      by hand this task: scrolling to it reveals blank background,
//      and the one time this was tried as a before/after SCREENSHOT
//      diff instead, it still "failed" -- scrolling shifts every
//      visible pixel on screen regardless of whether what's newly
//      revealed is meaningful, so a pixel diff alone can't distinguish
//      a real defect from this quirk either). The correct check:
//      find every element whose right edge exceeds the viewport, then
//      drop any that are themselves (or have an ancestor) invisible in
//      their current state (`display:none`, `visibility:hidden`, or
//      an effective `opacity` of 0 -- opacity isn't inherited as a
//      *value* but IS inherited as a *rendering effect*, so the
//      ancestor chain has to be walked for that one). Only a VISIBLE
//      element overflowing the viewport counts as a real defect.
//   3. Card header/body left-edge alignment -- within each `.card`,
//      its own heading (h2/h3, or `.card-title`) and its first
//      non-heading content child must start at the same left x
//      (>1px tolerance) -- this is exactly the StatsTable title-
//      indentation bug this session found and fixed, generalized to
//      every card.
//   4. Sibling-same-row top-edge alignment -- within a `.card-grid` or
//      `.two-col-layout` container, direct children are assigned to
//      rows by the container's own computed `grid-template-columns`
//      track count (same N-per-row grouping the CSS grid itself uses,
//      since every child here spans exactly one column/row by design)
//      -- children in the same row must share the same top edge
//      (>1px tolerance).
//   5. Truncated name next to a visible badge -- any element matching
//      `.name, .col-name, .player-name` whose rendered text is
//      CSS-truncated (scrollWidth > clientWidth, i.e. ellipsis-clipped)
//      while a sibling badge/confidence element in the same row is
//      visible -- the exact "Micha..." bug this session found and
//      fixed on the home Leaders page.
//
// Usage: `npm run layout-check` (builds nothing itself -- run `npm run
// build` first, same as the other dist-dependent tests).

import { chromium } from "playwright-core";
import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const DIST_DIR = path.join(SITE_ROOT, "dist");
const WIDTHS = [1440, 375];
const PAGES = [
  // Site-wide, league-agnostic (public-launch-prep task, 2026-12-30)
  "/about/",
  // NHL
  "/",
  "/lines/",
  "/trending/",
  "/players/",
  "/players/8482078/", // skater (Lucas Raymond)
  "/players/8480193/", // goalie (Daniil Tarasov)
  // PWHL / Clutch
  "/clutch/",
  "/clutch/lines/",
  "/clutch/trending/",
  "/clutch/players/",
  "/clutch/players/196/", // skater
  "/clutch/players/408/", // goalie
];

const MIME = {
  ".html": "text/html",
  ".css": "text/css",
  ".js": "text/javascript",
  ".svg": "image/svg+xml",
  ".json": "application/json",
  ".ico": "image/x-icon",
  ".png": "image/png",
  ".webmanifest": "application/manifest+json",
};

function startServer(root) {
  const server = createServer(async (req, res) => {
    try {
      let reqPath = decodeURIComponent(req.url.split("?")[0]);
      if (reqPath.endsWith("/")) reqPath += "index.html";
      let filePath = path.join(root, reqPath);
      try {
        const s = await stat(filePath);
        if (s.isDirectory()) filePath = path.join(filePath, "index.html");
      } catch {
        // fall through -- might still 404 below
      }
      const body = await readFile(filePath);
      const ext = path.extname(filePath);
      res.writeHead(200, { "Content-Type": MIME[ext] ?? "application/octet-stream" });
      res.end(body);
    } catch {
      res.writeHead(404);
      res.end("not found");
    }
  });
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => resolve(server));
  });
}

/** Groups a row-container's direct children into rows using the
 * container's own computed grid-template-columns track count (falls
 * back to "all one row" for a flex/other display, which is correct for
 * .two-col-layout at narrow widths where it collapses to one column
 * and nothing is side-by-side anyway). */
async function checkSiblingRowAlignment(page) {
  return page.evaluate(() => {
    const problems = [];
    const containers = document.querySelectorAll(".card-grid, .two-col-layout");
    for (const container of containers) {
      const children = [...container.children].filter((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      });
      if (children.length < 2) continue;
      const style = getComputedStyle(container);
      let perRow = children.length; // default: treat as one row (e.g. flex-wrap or collapsed single column)
      if (style.display.includes("grid")) {
        const tracks = style.gridTemplateColumns.trim().split(/\s+/).filter(Boolean);
        if (tracks.length > 0) perRow = tracks.length;
      }
      if (perRow < 1) perRow = children.length;
      for (let i = 0; i < children.length; i += perRow) {
        const row = children.slice(i, i + perRow);
        if (row.length < 2) continue;
        const tops = row.map((el) => el.getBoundingClientRect().top);
        const min = Math.min(...tops);
        const max = Math.max(...tops);
        if (max - min > 1) {
          problems.push({
            container: container.className,
            rowIndex: i / perRow,
            topDelta: Math.round((max - min) * 10) / 10,
          });
        }
      }
    }
    return problems;
  });
}

async function checkHorizontalOverflow(page) {
  return page.evaluate(() => {
    function isEffectivelyHidden(el) {
      // A closed native <details> (Last10GamesTable's "Show all N
      // games", no JS) hides its content via a UA mechanism that does
      // NOT show up as computed display:none/visibility:hidden/opacity:0
      // in this Chromium build (confirmed by hand: a closed details's
      // <table> still computes display:"table") -- it has to be
      // special-cased, or every page with 10+ games falsely "fails"
      // this check on its own intentionally-collapsed older rows. The
      // <summary> itself is always visible regardless of [open].
      const closedDetails = el.closest("details:not([open])");
      if (closedDetails) {
        const summary = closedDetails.querySelector(":scope > summary");
        const insideSummary = summary && (summary === el || summary.contains(el));
        if (!insideSummary) return true;
      }
      let node = el;
      while (node && node.nodeType === 1) {
        const cs = getComputedStyle(node);
        if (cs.display === "none") return true;
        if (parseFloat(cs.opacity) === 0) return true;
        node = node.parentElement;
      }
      // visibility is a genuinely inherited CSS property -- getComputedStyle
      // on the element itself already resolves that inheritance, so (unlike
      // opacity) there's no need to walk ancestors for it separately.
      return getComputedStyle(el).visibility === "hidden";
    }
    // Several cards (StatsTable, PlayersIndexPage's roster, Last10Table)
    // deliberately scroll horizontally WITHIN their own bounded box
    // (`.table-scroll { overflow-x: auto }`, Task 2's own "overflow-x:
    // auto only, never a page-level scrollbar" instruction) -- a wide
    // <table> inside one of those is correct, not a defect. Only an
    // element whose overflow is NOT contained by some scrollable/
    // clipping ancestor between it and <body> represents a real
    // page-level horizontal-scroll bug.
    function isContainedByScrollableAncestor(el) {
      let node = el.parentElement;
      while (node && node !== document.body) {
        const overflowX = getComputedStyle(node).overflowX;
        if (overflowX === "auto" || overflowX === "scroll" || overflowX === "hidden" || overflowX === "clip") {
          return true;
        }
        node = node.parentElement;
      }
      return false;
    }
    const clientWidth = document.documentElement.clientWidth;
    const offenders = [];
    for (const el of document.querySelectorAll("body *")) {
      const r = el.getBoundingClientRect();
      if (r.width <= 0 || r.right <= clientWidth + 1) continue;
      if (isEffectivelyHidden(el)) continue;
      if (isContainedByScrollableAncestor(el)) continue;
      offenders.push({ tag: el.tagName.toLowerCase(), cls: el.className, right: Math.round(r.right) });
    }
    return { offenders, clientWidth };
  });
}

async function checkCardOverflow(page) {
  return page.evaluate(() => {
    // Same "ignore an invisible descendant's layout box" principle as
    // the horizontal-scroll check, for the same reason: an InfoIcon's
    // `.info-tip` (position:absolute, visibility:hidden/opacity:0 by
    // default) extends below the icon regardless of which ancestor it
    // visually tooltips from, and that absolute box's bottom edge
    // contributes to its DOM ancestor's `scrollHeight` even though
    // `position:absolute` positions it relative to `.info-icon`'s own
    // containing block, not the card -- a real, confirmed example:
    // `.streaks.card` on a real skater page measured
    // scrollHeight=166/clientHeight=144 with a verified-clean
    // screenshot (no clipped text, no scrollbar) once this was traced
    // down. A naive scrollHeight>clientHeight check would flag that
    // card every time, even though nothing is actually wrong. Instead,
    // measure the bottom-most edge of only the VISIBLE descendants.
    function isEffectivelyHidden(el) {
      // See checkHorizontalOverflow's identical helper for why a closed
      // native <details> ("Show all N games") needs this special case
      // too -- without it, every player with more than the rolling
      // window's worth of games falsely "fails" on its own
      // intentionally-collapsed older rows.
      const closedDetails = el.closest("details:not([open])");
      if (closedDetails) {
        const summary = closedDetails.querySelector(":scope > summary");
        const insideSummary = summary && (summary === el || summary.contains(el));
        if (!insideSummary) return true;
      }
      let node = el;
      while (node && node.nodeType === 1) {
        const cs = getComputedStyle(node);
        if (cs.display === "none") return true;
        if (parseFloat(cs.opacity) === 0) return true;
        node = node.parentElement;
      }
      return getComputedStyle(el).visibility === "hidden";
    }
    const problems = [];
    for (const card of document.querySelectorAll(".card")) {
      const cardRect = card.getBoundingClientRect();
      let maxBottom = cardRect.top;
      for (const el of card.querySelectorAll("*")) {
        const r = el.getBoundingClientRect();
        if (r.height <= 0 || r.bottom <= maxBottom) continue;
        if (isEffectivelyHidden(el)) continue;
        maxBottom = r.bottom;
      }
      const visibleContentHeight = maxBottom - cardRect.top;
      // A 2px tolerance, not 1px, here specifically -- sub-pixel
      // layout rounding on a roster table's last row was observed to
      // produce a real-but-meaningless 1px delta (89 vs 88) with
      // nothing visually overflowing; 1px tolerance is kept everywhere
      // else in this file (header/body alignment, sibling-row
      // alignment, name truncation) since those checks compare exact
      // edges rather than a measured scroll height prone to the same
      // rounding noise.
      if (visibleContentHeight > card.clientHeight + 2) {
        problems.push({
          card: card.className,
          scrollHeight: Math.round(visibleContentHeight),
          clientHeight: card.clientHeight,
        });
      }
    }
    return problems;
  });
}

async function checkHeaderBodyAlignment(page) {
  return page.evaluate(() => {
    const problems = [];
    for (const card of document.querySelectorAll(".card")) {
      const heading = card.querySelector(":scope > h2, :scope > h3, :scope > .card-title, :scope > h2.card-title, :scope > h3.card-title");
      if (!heading) continue;
      const headingLeft = heading.getBoundingClientRect().left;
      // First non-heading, visible direct child after the heading.
      let bodyEl = null;
      for (const child of card.children) {
        if (child === heading) continue;
        const r = child.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) {
          bodyEl = child;
          break;
        }
      }
      if (!bodyEl) continue;
      const bodyLeft = bodyEl.getBoundingClientRect().left;
      if (Math.abs(headingLeft - bodyLeft) > 1) {
        problems.push({
          card: card.className,
          headingLeft: Math.round(headingLeft * 10) / 10,
          bodyLeft: Math.round(bodyLeft * 10) / 10,
        });
      }
    }
    return problems;
  });
}

async function checkTruncatedNameWithBadge(page) {
  return page.evaluate(() => {
    const problems = [];
    const nameEls = document.querySelectorAll(".name, .col-name, .player-name, .trio-chip-name");
    for (const nameEl of nameEls) {
      const isTruncated = nameEl.scrollWidth > nameEl.clientWidth + 1;
      if (!isTruncated) continue;
      const row = nameEl.closest(".row-link, tr, li") ?? nameEl.parentElement;
      if (!row) continue;
      const badge = row.querySelector(".confidence-badge, .badge");
      if (badge && badge.getBoundingClientRect().width > 0) {
        problems.push({ text: nameEl.textContent?.trim() });
      }
    }
    return problems;
  });
}

async function main() {
  const server = await startServer(DIST_DIR);
  const { port } = server.address();
  const baseUrl = `http://127.0.0.1:${port}`;

  const browser = await chromium.launch();
  const checkedPages = [];
  const failures = [];

  for (const pagePath of PAGES) {
    const url = baseUrl + pagePath;
    let pageExists = true;
    for (const width of WIDTHS) {
      const context = await browser.newContext({ viewport: { width, height: 900 } });
      const page = await context.newPage();
      const response = await page.goto(url, { waitUntil: "networkidle" });
      if (!response || response.status() >= 400) {
        pageExists = false;
        await context.close();
        break;
      }

      const label = `${pagePath} @ ${width}px`;
      checkedPages.push(label);

      // 1. Card vertical overflow.
      for (const p of await checkCardOverflow(page)) {
        failures.push(`[card-overflow] ${label}: .${p.card.split(" ").join(".")} scrollHeight=${p.scrollHeight} > clientHeight=${p.clientHeight}`);
      }

      // 2. Horizontal scroll: a VISIBLE element overflowing the
      // viewport (see the module docstring for why this isn't a naive
      // scrollWidth/screenshot-diff check).
      const { offenders } = await checkHorizontalOverflow(page);
      for (const o of offenders) {
        failures.push(`[horizontal-scroll] ${label}: visible <${o.tag} class="${o.cls}"> right edge at ${o.right}px exceeds the ${width}px viewport`);
      }

      // 3. Card header/body left-edge alignment.
      for (const p of await checkHeaderBodyAlignment(page)) {
        failures.push(`[header-body-alignment] ${label}: .${p.card.split(" ").join(".")} heading left=${p.headingLeft} vs body left=${p.bodyLeft}`);
      }

      // 4. Sibling-same-row top-edge alignment.
      for (const p of await checkSiblingRowAlignment(page)) {
        failures.push(`[sibling-row-alignment] ${label}: .${p.container.split(" ").join(".")} row ${p.rowIndex} top delta=${p.topDelta}px`);
      }

      // 5. Truncated name with a visible badge.
      for (const p of await checkTruncatedNameWithBadge(page)) {
        failures.push(`[truncated-name-with-badge] ${label}: "${p.text}" is truncated next to a visible badge`);
      }

      await context.close();
    }
    if (!pageExists) {
      console.log(`SKIP ${pagePath} (not in this build -- route doesn't exist)`);
    }
  }

  await browser.close();
  server.close();

  console.log(`\nChecked ${checkedPages.length} page/width combinations:`);
  for (const p of checkedPages) console.log(`  - ${p}`);

  if (failures.length > 0) {
    console.log(`\n${failures.length} layout problem(s) found:\n`);
    for (const f of failures) console.log(`  FAIL ${f}`);
    process.exitCode = 1;
  } else {
    console.log("\nAll layout checks passed.");
  }
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
