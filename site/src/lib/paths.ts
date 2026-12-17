// Single place deciding where this site reads data from -- mirrors
// pipeline/wingdex_pipeline/io_paths.py's role on the Python side ("one
// place defining where files live").
//
// WINGDEX_DATA_DIR controls the *content* directory (nhl/players/*.json,
// nhl/det/team_summary.json, labels.json) -- default "../data", i.e. the
// real pipeline output one level up from site/. Point it at ./sample-data
// to build/test without ever running the pipeline.
//
// TEAM is a site-side constant, not config: wingdex is a single-team fan
// site (the Red Wings) by design, so there's no per-request team
// selection to thread through -- same assumption the pipeline's own
// `--team` default (DET) makes.
//
// The schema directory is deliberately NOT affected by WINGDEX_DATA_DIR:
// data/schema/ is the committed contract (same files whether you're reading
// real or sample content), so it's always resolved relative to the repo
// root, one level up from site/, regardless of which content dir is active.
import path from "node:path";

// Deliberately process.cwd(), not an import.meta.url-relative path: Astro's
// build bundles this module into dist/.prerender/chunks/ during
// `astro build`, which would change what "relative to this file" means at
// build time vs. dev time. Every site npm script (dev/build/check/test) is
// documented to run with site/ as the working directory (see README "Run
// the site locally"), so process.cwd() is the stable anchor here.
const SITE_ROOT = process.cwd();
const REPO_ROOT = path.resolve(SITE_ROOT, "..");

export function dataDir(): string {
  const override = process.env.WINGDEX_DATA_DIR;
  if (override && override.trim() !== "") {
    return path.resolve(SITE_ROOT, override);
  }
  return path.resolve(SITE_ROOT, "../data");
}

export function schemaDir(): string {
  return path.resolve(REPO_ROOT, "data/schema");
}

export function playersDir(): string {
  return path.join(dataDir(), "nhl", "players");
}

export function labelsPath(): string {
  return path.join(dataDir(), "labels.json");
}

export const TEAM = "det";

export function teamSummaryPath(): string {
  return path.join(dataDir(), "nhl", TEAM, "team_summary.json");
}
