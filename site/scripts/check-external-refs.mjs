#!/usr/bin/env node
// Scans built HTML for any reference to an external script, stylesheet,
// font, or image host. This site ships zero third-party scripts/fonts/
// CDNs/analytics/trackers by design (see README.md "Fail closed" /
// docs/ARCHITECTURE.md) -- this is the automated check that a future
// change (an added library, a copy-pasted <script src> from a tutorial)
// doesn't silently reintroduce one. Outbound footer attribution links are
// allowed only against an explicit allowlist, since those are anchors a
// person clicks, not a resource the browser fetches on page load.
//
// Usable two ways (see package.json):
//   node scripts/check-external-refs.mjs dist   -- standalone CLI, exits 1 on any finding
//   import { scanHtml, findExternalRefsInDir } from this file -- used by tests/external-refs.test.ts
import fs from "node:fs";
import path from "node:path";

// Anchors (footer attribution / outbound links a person clicks) are fine
// against this allowlist; everything else external is not.
export const ALLOWED_OUTBOUND_LINK_HOSTS = [
  "github.com",
  "nhl.com",
  "www.nhl.com",
  "api-web.nhle.com",
  "api.nhle.com",
  // PWHL/HockeyTech footer attribution (Footer.astro, Clutch pages only)
  // -- the two links the feed's own response requires, verbatim, per
  // docs/DATA-SOURCES.md 2.9.4.
  "leaguestat.com",
  "hockeytech.com",
];

const RESOURCE_PATTERNS = [
  { attr: "src", tag: "script" },
  { attr: "src", tag: "img" },
  { attr: "href", tag: "link" },
];

/**
 * @param {string} html
 * @returns {{kind: string, url: string}[]} external resource references found (never anchors).
 */
export function scanHtml(html) {
  const findings = [];

  // <script src="...">, <img src="...">, <link href="..."> -- resource
  // loads, which must always be same-origin (relative, or no scheme) or a
  // data: URI. We deliberately do NOT flag <a href> here -- those are
  // outbound links, checked separately against the allowlist above.
  for (const { attr, tag } of RESOURCE_PATTERNS) {
    const tagRegex = new RegExp(`<${tag}\\b[^>]*\\b${attr}\\s*=\\s*["']([^"']+)["'][^>]*>`, "gi");
    let match;
    while ((match = tagRegex.exec(html)) !== null) {
      const url = match[1];
      if (isExternal(url)) {
        findings.push({ kind: `<${tag} ${attr}>`, url });
      }
    }
  }

  // @font-face / any CSS url(...) inlined in a <style> block.
  const cssUrlRegex = /url\(\s*["']?([^"')]+)["']?\s*\)/gi;
  let cssMatch;
  while ((cssMatch = cssUrlRegex.exec(html)) !== null) {
    const url = cssMatch[1];
    if (isExternal(url) && !url.startsWith("data:")) {
      findings.push({ kind: "css url()", url });
    }
  }

  return findings;
}

const ANCHOR_HREF_REGEX = /<a\b[^>]*\bhref\s*=\s*["']([^"']+)["'][^>]*>/gi;

/**
 * Outbound <a href> links (a person clicks these; the browser never
 * fetches them on page load) are allowed only against
 * ALLOWED_OUTBOUND_LINK_HOSTS -- everything else external here is
 * flagged exactly like a resource reference would be. Same-origin,
 * relative, and `#fragment`/`mailto:`/`tel:` links are never flagged.
 * @param {string} html
 * @returns {{kind: string, url: string}[]}
 */
export function scanAnchorsForDisallowedHosts(html) {
  const findings = [];
  let match;
  while ((match = ANCHOR_HREF_REGEX.exec(html)) !== null) {
    const url = match[1];
    if (!isExternal(url)) continue;
    if (url.startsWith("mailto:") || url.startsWith("tel:")) continue;
    let hostname;
    try {
      hostname = new URL(url).hostname;
    } catch {
      findings.push({ kind: "<a href> (unparseable URL)", url });
      continue;
    }
    if (!ALLOWED_OUTBOUND_LINK_HOSTS.includes(hostname)) {
      findings.push({ kind: "<a href>", url });
    }
  }
  return findings;
}

/**
 * @param {string} dir
 * @returns {{file: string, kind: string, url: string}[]}
 */
export function findDisallowedOutboundLinksInDir(dir) {
  const findings = [];
  for (const file of listHtmlFiles(dir)) {
    const html = fs.readFileSync(file, "utf-8");
    for (const f of scanAnchorsForDisallowedHosts(html)) {
      findings.push({ file: path.relative(dir, file), ...f });
    }
  }
  return findings;
}

/**
 * @param {string} dir
 * @returns {{file: string, kind: string, url: string}[]}
 */
export function findExternalRefsInDir(dir) {
  const findings = [];
  const htmlFiles = listHtmlFiles(dir);
  for (const file of htmlFiles) {
    const html = fs.readFileSync(file, "utf-8");
    for (const f of scanHtml(html)) {
      findings.push({ file: path.relative(dir, file), ...f });
    }
  }
  return findings;
}

function listHtmlFiles(dir) {
  if (!fs.existsSync(dir)) return [];
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...listHtmlFiles(full));
    else if (entry.name.endsWith(".html")) out.push(full);
  }
  return out;
}

function isExternal(url) {
  if (url.startsWith("data:")) return false;
  if (url.startsWith("/") || url.startsWith("./") || url.startsWith("../")) return false;
  if (!/^[a-z]+:\/\//i.test(url) && !url.startsWith("//")) return false; // relative, no scheme
  return true;
}

// --- CLI entry point ---
const isMain = import.meta.url === `file://${process.argv[1]}`;
if (isMain) {
  const dir = process.argv[2] ?? "dist";
  if (!fs.existsSync(dir)) {
    console.error(`[check-external-refs] directory does not exist: ${dir} -- run \`npm run build\` first.`);
    process.exit(1);
  }
  const findings = findExternalRefsInDir(dir);
  const disallowedLinks = findDisallowedOutboundLinksInDir(dir);
  if (findings.length > 0 || disallowedLinks.length > 0) {
    if (findings.length > 0) {
      console.error(`[check-external-refs] found ${findings.length} external resource reference(s):`);
      for (const f of findings) {
        console.error(`  - ${f.file}: ${f.kind} -> ${f.url}`);
      }
    }
    if (disallowedLinks.length > 0) {
      console.error(`[check-external-refs] found ${disallowedLinks.length} outbound link(s) not on the allowlist:`);
      for (const f of disallowedLinks) {
        console.error(`  - ${f.file}: ${f.kind} -> ${f.url}`);
      }
    }
    process.exit(1);
  }
  console.log(
    `[check-external-refs] clean: no external script/stylesheet/font/image references, and every outbound link is on the allowlist, in ${dir}.`,
  );
}
