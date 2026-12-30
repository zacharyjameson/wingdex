import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Regression test for the home page row-formatting bug (2026-12-18):
// LeaderList.astro and FormList.astro used to render a name and its
// position code as two adjacent <span>s with no text between them --
// visually separated only by CSS flex gap, so the actual DOM TEXT (what
// a screen reader reads, or what you get pasting the page) collapsed to
// "Lucas RaymondLW" with no space. The fix adds real text nodes (a
// literal space, parentheses) between every name and position, and
// between a row's name/position and its value -- this test strips all
// HTML tags and checks the rendered TEXT itself, not the markup, so it
// can't pass on CSS-only separation.
//
// Same build-ordering convention as the other dist-dependent tests in
// this suite: `npm test` always builds first; a bare `vitest run` during
// local dev may not have a dist/ yet, so this skips rather than fails.

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));

function stripTags(html: string): string {
  return html
    .replace(/<[^>]+>/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function readDist(relPath: string): string | null {
  const file = path.join(SITE_ROOT, "dist", relPath);
  if (!fs.existsSync(file)) return null;
  return fs.readFileSync(file, "utf-8");
}

// A position code in a parenthesized suffix -- "(LW)", "(C)", "(D)",
// "(G)" -- preceded by a space, with at least one more space after the
// closing paren before the row's value (never "NameLW" or "(LW)34").
const NAME_POS_VALUE = /\S(?: \S+)* \([A-Z]{1,2}\) \S/;

// LeaderList.astro (styling pass v2, D2 row rebuild): the leader list's
// own rows dropped the "(POS)" parentheses in favor of a plain position
// PILL (rank / name / pill / value, as a 4-column grid, per-row -- see
// that component's own comment) -- still real, space-separated text
// nodes ("1 Lucas Raymond LW 34 pts", never "1Lucas RaymondLW34pts"),
// just without the parens. FormList.astro (the "who's trending" lists
// below) is UNCHANGED and still uses "(POS)" -- see the second test.
const STARTS_WITH_RANK = /^\d+ \S/;
// A position code followed by a value, each separated by real spaces
// (never run together) -- same flexible "some char, then zero or more
// space+word chunks, then POS, then a value" shape as NAME_POS_VALUE
// above, just without the parens around POS.
const NAME_POS_VALUE_NO_PARENS = /\S(?: \S+)* [A-Z]{1,2} \S/;

describe("Leaders/Trending pages' rows — rendered TEXT (not just markup) separates rank, name, position, and value", () => {
  // Team-home-page task (2026-12-30): these rows moved off the bare
  // league route when it became the Team page -- LeaderList rows live
  // at /leaders/ now, form-highlight rows at /trending/ (that move
  // itself dates to the 2026-12-23 home-page split; this file's
  // assertions were still pointed at the old "index.html" bare route
  // until now, so the second test below had been silently skipping
  // via its own `if (!row) return` ever since).
  it("a leader row's stripped text reads 'rank Name POS value', never 'rankNamePOSvalue'", () => {
    const html = readDist("leaders/index.html");
    if (!html) return;
    const row = html.match(/<li class="row"[^>]*>\s*<a[^>]*href="\/players\/\d+\/"[\s\S]*?<\/li>/);
    expect(row).not.toBeNull();
    const text = stripTags(row![0]);
    expect(text).toMatch(STARTS_WITH_RANK);
    expect(text).toMatch(NAME_POS_VALUE_NO_PARENS);
  });

  it("a form-highlight row (heating up / cooling off / standout / down year) separates name, position, and tag with real text, not CSS gap alone", () => {
    const html = readDist("trending/index.html");
    if (!html) return;
    const row = html.match(/<section class="form-list[\s\S]*?<li[^>]*>\s*<a href="\/players\/\d+\/"[\s\S]*?<\/li>/);
    if (!row) return; // every form list may be legitimately empty on a given build's data
    const text = stripTags(row[0]);
    expect(text).toMatch(NAME_POS_VALUE);
  });
});
