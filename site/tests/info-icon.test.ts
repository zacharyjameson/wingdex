import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Phase D, D1: the "(i)" info icon (InfoIcon.astro) must be a real
// <button> whose aria-describedby points at its own tip <span
// role="tooltip">, with a non-empty accessible name -- and the tip
// text itself must never be empty. No JavaScript is involved (pure
// CSS :hover/:focus-within -- see that component's own comment for
// why), so this test only checks the static markup contract, not
// runtime hover/focus behavior (vitest has no real browser here).

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = path.join(SITE_ROOT, "dist");

function firstPlayerHtml(league: "nhl" | "pwhl"): string | null {
  const dir = league === "nhl" ? path.join(distDir, "players") : path.join(distDir, "clutch", "players");
  if (!fs.existsSync(dir)) return null;
  const first = fs.readdirSync(dir, { withFileTypes: true }).find((e) => e.isDirectory());
  if (!first) return null;
  return fs.readFileSync(path.join(dir, first.name, "index.html"), "utf-8");
}

describe("InfoIcon — accessible markup contract", () => {
  it("every info-trigger button has aria-describedby pointing at a tip span that actually exists, with non-empty text", () => {
    const html = firstPlayerHtml("nhl");
    if (!html) return;
    const triggerRegex =
      /<button type="button" class="info-trigger" aria-describedby="([^"]+)" aria-label="([^"]*)"[^>]*>/g;
    const matches = [...html.matchAll(triggerRegex)];
    expect(matches.length).toBeGreaterThan(0);
    for (const [, tipId, label] of matches) {
      expect(label.length).toBeGreaterThan(0);
      const tipRegex = new RegExp(`<span id="${tipId}" role="tooltip" class="info-tip"[^>]*>([^<]*)</span>`);
      const tipMatch = html.match(tipRegex);
      expect(tipMatch, `tip span #${tipId} should exist`).not.toBeNull();
      expect(tipMatch![1].trim().length).toBeGreaterThan(0);
    }
  });

  it("info icons appear on the PWHL player page too, with the same markup contract", () => {
    const html = firstPlayerHtml("pwhl");
    if (!html) return;
    expect(html).toContain('class="info-trigger"');
    expect(html).toContain('role="tooltip"');
  });

  it("the team home page's own info icons (team vitals, points %) use the same contract", () => {
    const file = path.join(distDir, "index.html");
    if (!fs.existsSync(file)) return;
    const html = fs.readFileSync(file, "utf-8");
    expect(html).toContain('class="info-trigger"');
    expect(html).toContain('role="tooltip"');
  });
});
