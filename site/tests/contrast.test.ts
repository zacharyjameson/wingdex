import { describe, it, expect } from "vitest";

// Team-themes task (2026-12-23): a real, computed WCAG-contrast guard for
// the per-league design tokens in src/styles/global.css -- not a visual
// check, a math one, so a future color edit that quietly breaks AA fails
// `npm test` instead of waiting for someone to notice by eye.
//
// Percentile is explained the first time it comes up elsewhere on this
// site, not here -- this file is pure color math. WCAG 2.x contrast ratio
// between two colors is (L1+0.05)/(L2+0.05), L1 the lighter's relative
// luminance, L2 the darker's -- 1:1 is identical, 21:1 is black-on-white.
// AA requires >=4.5:1 for ordinary text and >=3:1 for "large text" (>=24px,
// or >=19px bold) and for meaningful UI-graphic elements (focus rings,
// icon fills) -- see https://www.w3.org/TR/WCAG21/#contrast-minimum and
// #non-text-contrast.
//
// These hex values are copied from global.css's two theme blocks
// (body.league-nhl / body.league-pwhl) and the shared :root block --
// KEEP THEM IN SYNC with that file by hand; this test has no CSS parser,
// deliberately, to avoid a build-time dependency for something this small.
// It checks every (foreground, background) pair this stylesheet actually
// paints together (grep the real `color:`/`background:` declarations
// against each other) -- not a blind cross product of all ten tokens,
// which would also flag combinations nothing ever renders.

interface RGB {
  r: number;
  g: number;
  b: number;
}

function hexToRgb(hex: string): RGB {
  const clean = hex.replace("#", "");
  return {
    r: parseInt(clean.slice(0, 2), 16),
    g: parseInt(clean.slice(2, 4), 16),
    b: parseInt(clean.slice(4, 6), 16),
  };
}

function channelLinear(c: number): number {
  const normalized = c / 255;
  return normalized <= 0.03928 ? normalized / 12.92 : Math.pow((normalized + 0.055) / 1.055, 2.4);
}

function relativeLuminance(hex: string): number {
  const { r, g, b } = hexToRgb(hex);
  return 0.2126 * channelLinear(r) + 0.7152 * channelLinear(g) + 0.0722 * channelLinear(b);
}

function contrastRatio(hexA: string, hexB: string): number {
  const lumA = relativeLuminance(hexA);
  const lumB = relativeLuminance(hexB);
  const lighter = Math.max(lumA, lumB);
  const darker = Math.min(lumA, lumB);
  return (lighter + 0.05) / (darker + 0.05);
}

const AA_NORMAL_TEXT = 4.5;
const AA_LARGE_TEXT_OR_UI_GRAPHIC = 3.0;

interface ThemeTokens {
  bg: string;
  surface: string;
  surfaceTwo: string;
  surfaceTwoContrast: string;
  border: string;
  text: string;
  muted: string;
  chipBg: string;
  accent: string;
  accentContrast: string;
  accentTwo: string;
  accentTwoContrast: string;
  link: string;
}

// Shared (non-team) tokens, same in both themes -- see global.css's :root.
const chipHotBg = "#3a2016";
const chipHotText = "#ffb088";
const chipColdBg = "#16293a";
const chipColdText = "#9cc7ec";
const warningBg = "#3a2f00";
const warningText = "#ffd76a";
const bannerBg = "#8a6d00";
const bannerText = "#fff6d9";

const wings: ThemeTokens = {
  bg: "#0d0d0d",
  surface: "#1c1917",
  surfaceTwo: "#efe6d2",
  surfaceTwoContrast: "#1c1917",
  border: "#3d352c",
  text: "#f5f3ef",
  muted: "#b7b0a6",
  chipBg: "#27221d",
  accent: "#ce1126",
  accentContrast: "#ffffff",
  accentTwo: "#6b4a2b",
  accentTwoContrast: "#ffffff",
  link: "#ff5c72",
};

const clutch: ThemeTokens = {
  bg: "#0a0b0d",
  surface: "#1b1c1f",
  surfaceTwo: "#c5c9d0",
  surfaceTwoContrast: "#16181b",
  border: "#3a3d42",
  text: "#f2f3f5",
  muted: "#a9adb3",
  chipBg: "#232528",
  accent: "#c5c9d0",
  accentContrast: "#16181b",
  accentTwo: "#d2202a",
  accentTwoContrast: "#ffffff",
  link: "#c5c9d0",
};

function realPairs(t: ThemeTokens) {
  return [
    // Ordinary body text (global.css `body`, `.card`).
    { name: "text on bg (body copy)", fg: t.text, bg: t.bg, min: AA_NORMAL_TEXT },
    { name: "text on surface (card copy)", fg: t.text, bg: t.surface, min: AA_NORMAL_TEXT },
    { name: "muted on bg", fg: t.muted, bg: t.bg, min: AA_NORMAL_TEXT },
    { name: "muted on surface", fg: t.muted, bg: t.surface, min: AA_NORMAL_TEXT },
    // Confidence badges / pos-pills / InfoIcon dot default state, all on
    // the neutral chip background.
    { name: "muted on chip-bg (badges/pills)", fg: t.muted, bg: t.chipBg, min: AA_NORMAL_TEXT },
    // Plain inline links (global.css `a`, Header.astro nav/site-name
    // hover, LeaderList/FormList/LineEffectivenessCard/PlayersIndexPage
    // text links) -- ordinary body-copy size, so the full 4.5:1 floor,
    // not the 3:1 large-text one.
    { name: "link on bg", fg: t.link, bg: t.bg, min: AA_NORMAL_TEXT },
    { name: "link on surface", fg: t.link, bg: t.surface, min: AA_NORMAL_TEXT },
    // Text drawn ON a solid accent/accent-2/surface-2 fill (skip-link,
    // league-switch active thumb label, avatar badge, InfoIcon hover
    // state, future accent-2 badges, any surface-2 highlight band).
    { name: "accent-contrast on accent fill", fg: t.accentContrast, bg: t.accent, min: AA_NORMAL_TEXT },
    { name: "accent-2-contrast on accent-2 fill", fg: t.accentTwoContrast, bg: t.accentTwo, min: AA_NORMAL_TEXT },
    { name: "surface-2-contrast on surface-2 fill", fg: t.surfaceTwoContrast, bg: t.surfaceTwo, min: AA_NORMAL_TEXT },
    // Raw --accent used as a FILL/bar/border directly against the page
    // (percentile-bar-fill, league-thumb, avatar badge, focus rings) --
    // a large/UI-graphic use, so only the 3:1 floor applies. This is the
    // one place the Wings' official red is deliberately allowed to be
    // under 4.5:1 -- see global.css's top comment.
    { name: "accent as fill on bg (UI graphic)", fg: t.accent, bg: t.bg, min: AA_LARGE_TEXT_OR_UI_GRAPHIC },
    { name: "accent as fill on surface (UI graphic)", fg: t.accent, bg: t.surface, min: AA_LARGE_TEXT_OR_UI_GRAPHIC },
  ];
}
// --border is deliberately NOT checked here: every real use of it in this
// stylesheet is a purely decorative hairline divider (a `.card`'s 1px
// outline, a table rule), which WCAG 1.4.11 explicitly exempts from any
// contrast minimum ("a pure decoration ... has no contrast requirement")
// -- unlike a focus ring or an input boundary, nothing depends on being
// able to SEE a card's edge for the page to still work. Forcing a subtle
// hairline up to 3:1 would make it look like an emphasis border, not a
// divider, for no real accessibility gain.

const sharedPairs = [
  { name: "chip-hot-text on chip-hot-bg", fg: chipHotText, bg: chipHotBg, min: AA_NORMAL_TEXT },
  { name: "chip-cold-text on chip-cold-bg", fg: chipColdText, bg: chipColdBg, min: AA_NORMAL_TEXT },
  { name: "warning-text on warning-bg", fg: warningText, bg: warningBg, min: AA_NORMAL_TEXT },
  { name: "banner-text on banner-bg", fg: bannerText, bg: bannerBg, min: AA_NORMAL_TEXT },
];

describe("Theme contrast — every real (text, background) pair clears its WCAG AA floor", () => {
  it("contrastRatio computes the textbook black-on-white and identical-color cases correctly", () => {
    expect(contrastRatio("#000000", "#ffffff")).toBeCloseTo(21, 0);
    expect(contrastRatio("#808080", "#808080")).toBeCloseTo(1, 1);
  });

  for (const [themeName, theme] of [
    ["Red Wings (league-nhl)", wings],
    ["Clutch (league-pwhl)", clutch],
  ] as const) {
    describe(themeName, () => {
      for (const pair of realPairs(theme)) {
        it(`${pair.name} >= ${pair.min}:1`, () => {
          const ratio = contrastRatio(pair.fg, pair.bg);
          expect(ratio).toBeGreaterThanOrEqual(pair.min);
        });
      }
    });
  }

  describe("shared (non-team) tokens -- same values in both themes", () => {
    for (const pair of sharedPairs) {
      it(`${pair.name} >= ${pair.min}:1`, () => {
        const ratio = contrastRatio(pair.fg, pair.bg);
        expect(ratio).toBeGreaterThanOrEqual(pair.min);
      });
    }
  });
});
