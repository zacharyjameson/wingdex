import { describe, it, expect } from "vitest";
import { homeHref, playersIndexHref, playerHref } from "../src/lib/urls.js";

// lib/urls.ts centralizes the one path convention used for every
// internal link (Header.astro's site name/Home/Players nav,
// LeaderList/FormList/players-index player links) so they stay correct
// whether astro.config.mjs's `base` is "/" (local dev) or a GitHub Pages
// project-site prefix like "/wingdex/" (WINGDEX_BASE_PATH). Astro/Vite
// statically replace import.meta.env.BASE_URL at build time, but under
// vitest it's a live, mutable property -- letting this test exercise
// both base-path cases directly, without spawning a real `astro build`
// (which, on top of being slow, would race other test files' own
// spawned builds over this repo's single shared .astro/ cache dir).
function withBaseUrl<T>(base: string, fn: () => T): T {
  const original = import.meta.env.BASE_URL;
  import.meta.env.BASE_URL = base;
  try {
    return fn();
  } finally {
    import.meta.env.BASE_URL = original;
  }
}

describe("lib/urls — every internal link respects the configured base path", () => {
  it("root base ('/'): home, players index, and a player page", () => {
    withBaseUrl("/", () => {
      expect(homeHref()).toBe("/");
      expect(playersIndexHref()).toBe("/players/");
      expect(playerHref(8482078)).toBe("/players/8482078/");
    });
  });

  it("a GitHub Pages project-site base path ('/wingdex/'): every link carries the prefix", () => {
    withBaseUrl("/wingdex/", () => {
      expect(homeHref()).toBe("/wingdex/");
      expect(playersIndexHref()).toBe("/wingdex/players/");
      expect(playerHref(8482078)).toBe("/wingdex/players/8482078/");
    });
  });

  // Phase C: the PWHL (Detroit Clutch) lives under an extra /clutch/
  // path segment -- the NHL (Red Wings) keeps the original un-prefixed
  // routes so no existing link changes.
  it("the pwhl league adds a /clutch/ segment, root base", () => {
    withBaseUrl("/", () => {
      expect(homeHref("pwhl")).toBe("/clutch/");
      expect(playersIndexHref("pwhl")).toBe("/clutch/players/");
      expect(playerHref(13, "pwhl")).toBe("/clutch/players/13/");
    });
  });

  it("the pwhl league adds a /clutch/ segment, after the GitHub Pages base path", () => {
    withBaseUrl("/wingdex/", () => {
      expect(homeHref("pwhl")).toBe("/wingdex/clutch/");
      expect(playersIndexHref("pwhl")).toBe("/wingdex/clutch/players/");
      expect(playerHref(13, "pwhl")).toBe("/wingdex/clutch/players/13/");
    });
  });

  it("nhl is the default league when omitted, for every existing call site", () => {
    withBaseUrl("/", () => {
      expect(homeHref("nhl")).toBe(homeHref());
      expect(playersIndexHref("nhl")).toBe(playersIndexHref());
      expect(playerHref(8482078, "nhl")).toBe(playerHref(8482078));
    });
  });
});
