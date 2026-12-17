import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { scanHtml, findExternalRefsInDir } from "../scripts/check-external-refs.mjs";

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
});
