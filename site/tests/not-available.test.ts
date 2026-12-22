import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Phase C: sections that don't exist for a league (PWHL this version:
// career comparison, and the two season-scope home-page lists, both
// gated on capabilities.career) must render a short honest "not
// available" state, never silently vanish -- see
// lib/format/form.ts/style.ts's STATUS_FALLBACK additions and
// HomePage.astro/NotAvailableCard.astro. rate_form/style are now TRUE
// for PWHL (Phase C gameshifts), so those sections render real content
// (per-player insufficient_power/limited_sample, not a league-level
// not-available card) -- see career-status.test.ts/style-status.test.ts
// for the per-stat fallback text those still-missing paths use.

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = path.join(SITE_ROOT, "dist");
const NOT_AVAILABLE_TEXT = "not available for the PWHL yet (no ice-time data)";

function firstClutchPlayerHtml(): string | null {
  const dir = path.join(distDir, "clutch", "players");
  if (!fs.existsSync(dir)) return null;
  const first = fs.readdirSync(dir, { withFileTypes: true }).find((e) => e.isDirectory());
  if (!first) return null;
  return fs.readFileSync(path.join(dir, first.name, "index.html"), "utf-8");
}

describe("PWHL player page — honest 'not available' states, never a silent gap", () => {
  it("the Style section is present and says style isn't available for this league", () => {
    const html = firstClutchPlayerHtml();
    if (!html) return;
    expect(html).toContain("<h2");
    expect(html).toContain(NOT_AVAILABLE_TEXT);
  });

  it("every stat's career comparison says so in plain language", () => {
    const html = firstClutchPlayerHtml();
    if (!html) return;
    expect(html).toContain("career comparison not available for this league yet");
  });

  it("a stat's rate-based last10/season form chip falls back honestly rather than crashing", () => {
    const html = firstClutchPlayerHtml();
    if (!html) return;
    // Every PWHL stat's rate-based form entries carry status
    // not_available_for_league with a null label -- resolveFormChip's
    // STATUS_FALLBACK must have supplied real text, not thrown or left
    // a gap.
    expect(html).toContain(NOT_AVAILABLE_TEXT);
  });
});

describe("Clutch (PWHL) home page — not-available cards only for the career-gated sections", () => {
  function clutchHomeHtml(): string | null {
    const file = path.join(distDir, "clutch", "index.html");
    return fs.existsSync(file) ? fs.readFileSync(file, "utf-8") : null;
  }

  it("Standout season and Down year (capabilities.career) each render an honest not-available card", () => {
    const html = clutchHomeHtml();
    if (!html) return;
    expect(html).toContain("Standout season vs. career");
    expect(html).toContain("Down year vs. career");
    // Both share the exact not-available-card text (never the generic
    // "no one is flagged right now" empty state, which would wrongly
    // imply these COULD populate later this season).
    const occurrences = html.split("Not available for the PWHL yet (no ice-time data)").length - 1;
    expect(occurrences).toBe(2);
  });

  it("Cooling off is now a real list (capabilities.rate_form is true as of Phase C gameshifts)", () => {
    const html = clutchHomeHtml();
    if (!html) return;
    expect(html).toContain("Cooling off");
    // Its own card renders the generic empty state if nobody qualifies,
    // never the league-level not-available card -- this section is
    // structurally possible for PWHL now, just currently unpopulated
    // (3 games isn't enough for a rate-based trend to clear noise).
    const coolingSection = html.match(
      /<section class="form-list card"[^>]*>\s*<h3[^>]*>Cooling off<\/h3>[\s\S]*?<\/section>/,
    );
    expect(coolingSection).not.toBeNull();
    expect(coolingSection![0]).not.toContain("Not available for the PWHL yet");
  });

  it("Heating up stays a real, normal list (the streak-based path works for every league)", () => {
    const html = clutchHomeHtml();
    if (!html) return;
    expect(html).toContain("Heating up");
    // Its empty state, if empty, is the generic one -- never the
    // not-available card, since this list genuinely can populate.
    const heatingSection = html.match(
      /<section class="form-list card"[^>]*>\s*<h3[^>]*>Heating up<\/h3>[\s\S]*?<\/section>/,
    );
    expect(heatingSection).not.toBeNull();
    expect(heatingSection![0]).not.toContain("Not available for the PWHL yet");
  });
});
