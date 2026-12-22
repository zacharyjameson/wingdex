import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  scanHtml,
  findExternalRefsInDir,
  scanAnchorsForDisallowedHosts,
  findDisallowedOutboundLinksInDir,
} from "../scripts/check-external-refs.mjs";

describe("scanHtml — unit coverage, no build required", () => {
  it("flags an external <script src>", () => {
    const findings = scanHtml('<html><body><script src="https://evil.example.com/a.js"></script></body></html>');
    expect(findings).toHaveLength(1);
    expect(findings[0]!.kind).toBe("<script src>");
  });

  it("flags an external stylesheet <link href>", () => {
    const findings = scanHtml('<link rel="stylesheet" href="https://fonts.example.com/a.css">');
    expect(findings).toHaveLength(1);
  });

  it("flags an external <img src>", () => {
    const findings = scanHtml('<img src="https://nhl.com/logo.png">');
    expect(findings).toHaveLength(1);
  });

  it("flags an external font url() inside an inline <style> block", () => {
    const findings = scanHtml('<style>@font-face{src:url("https://fonts.example.com/f.woff2")}</style>');
    expect(findings).toHaveLength(1);
  });

  it("does not flag same-origin relative references", () => {
    const findings = scanHtml(
      '<script src="/_astro/page.js"></script><link rel="stylesheet" href="./styles.css"><img src="../img/x.png">',
    );
    expect(findings).toHaveLength(0);
  });

  it("does not flag data: URIs", () => {
    const findings = scanHtml('<img src="data:image/svg+xml;base64,AAAA">');
    expect(findings).toHaveLength(0);
  });

  it("does not flag an outbound <a href> (anchors are checked against an allowlist separately)", () => {
    const findings = scanHtml('<a href="https://nhl.com/stats">stats</a>');
    expect(findings).toHaveLength(0);
  });
});

describe("scanAnchorsForDisallowedHosts — outbound <a href> links, checked against the allowlist", () => {
  it("flags an outbound link to a host not on the allowlist", () => {
    const findings = scanAnchorsForDisallowedHosts('<a href="https://evil.example.com/a">x</a>');
    expect(findings).toHaveLength(1);
    expect(findings[0]!.kind).toBe("<a href>");
  });

  it("allows an outbound link to an allowlisted host (PWHL/HockeyTech attribution)", () => {
    const findings = scanAnchorsForDisallowedHosts(
      '<a href="http://leaguestat.com">a</a><a href="https://hockeytech.com">b</a><a href="https://nhl.com">c</a>',
    );
    expect(findings).toEqual([]);
  });

  it("does not flag a same-origin, relative, mailto:, or tel: link", () => {
    const findings = scanAnchorsForDisallowedHosts(
      '<a href="/players/">x</a><a href="#main">y</a><a href="mailto:a@example.com">z</a><a href="tel:+15551234567">w</a>',
    );
    expect(findings).toEqual([]);
  });
});

describe("findExternalRefsInDir — the real build output, when it exists", () => {
  const distDir = path.resolve(fileURLToPath(new URL("../dist/", import.meta.url)));

  it("the actual built site has zero external resource references", () => {
    if (!fs.existsSync(distDir)) {
      // `npm run test` always builds first (see package.json's pretest-style
      // `test` script), but a bare `vitest run` during local dev may not
      // have a dist/ yet -- skip rather than fail so unit tests stay fast
      // and this doesn't flake on build ordering. CI always builds first.
      return;
    }
    const findings = findExternalRefsInDir(distDir);
    expect(findings).toEqual([]);
  });

  it("the actual built site has zero outbound links off the allowlist", () => {
    if (!fs.existsSync(distDir)) return;
    const findings = findDisallowedOutboundLinksInDir(distDir);
    expect(findings).toEqual([]);
  });
});
