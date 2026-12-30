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
// documented to run with site/ as the working directory (see README.md
// "Run it locally"), so process.cwd() is the stable anchor here.
const SITE_ROOT = process.cwd();
const REPO_ROOT = path.resolve(SITE_ROOT, "..");

// Printed once per process, the first time any page/test asks for the data
// dir, so "which data is this build/dev-server actually reading?" is always
// answered in the terminal that launched it -- not just inferable from a
// SAMPLE DATA banner a reader might not notice. A stray WINGDEX_DATA_DIR set
// in one shell's environment (and never unset) is the single easiest way to
// have a long-running `astro dev` silently keep serving the committed
// sample-data fixture after real data changes underneath it; this makes
// that state visible instead of requiring a process inspection to find it.
let announced = false;

export function dataDir(): string {
  const override = process.env.WINGDEX_DATA_DIR;
  const resolved =
    override && override.trim() !== "" ? path.resolve(SITE_ROOT, override) : path.resolve(SITE_ROOT, "../data");
  if (!announced) {
    announced = true;
    const source = override && override.trim() !== "" ? `WINGDEX_DATA_DIR=${override}` : "default (../data)";
    // eslint-disable-next-line no-console -- deliberate startup diagnostic, not debug noise
    console.log(`[wingdex] reading data from ${resolved} (${source})`);
  }
  return resolved;
}

export function schemaDir(): string {
  return path.resolve(REPO_ROOT, "data/schema");
}

// Phase C (PWHL/Detroit Clutch site support): every path that used to
// be hardcoded to "nhl" now takes a `league` argument ("nhl" | "pwhl"),
// mirroring pipeline/wingdex_pipeline/io_paths.py's own league-parameterized
// functions -- the site reads exactly the directories the pipeline writes,
// never a league-specific shortcut. TEAM stays a single site-wide
// constant: both leagues' Detroit franchises use the same "det" directory
// name on disk (see io_paths.py's team_summary_path, which lowercases the
// team code the same way for either league).
export type League = "nhl" | "pwhl";

// Team-home-page task (2026-12-30): which of the five real routes under a
// league's home prefix the current page is. The league's bare home route
// (homeHref) is now the TEAM page, not Leaders -- the former single-page
// split (home-page-as-three-sub-pages, 2026-12-23) added "leaders" as its
// own default here; that default is now wrong for the new team page, so
// every one of the five list pages passes this explicitly (Layout/Header/
// HomeSubNav all take it as a required-in-practice prop on these pages).
// See lib/urls.ts's homeHref/leadersHref/linesHref/trendingHref/
// playersIndexHref and components/HomeSubNav.astro.
export type HomeSubpage = "team" | "leaders" | "lines" | "trending" | "players";

export function playersDir(league: League): string {
  return path.join(dataDir(), league, "players");
}

export function labelsPath(): string {
  return path.join(dataDir(), "labels.json");
}

export function leagueCapabilitiesPath(): string {
  return path.join(dataDir(), "league_capabilities.json");
}

export const TEAM = "det";

export function teamSummaryPath(league: League): string {
  return path.join(dataDir(), league, TEAM, "team_summary.json");
}

// Team-home-page task (2026-12-30): standings + team vitals + recent/
// upcoming games -- see data/schema/team_record.schema.json and
// pipeline/wingdex_pipeline/metrics/team_record.py. Same directory as
// team_summary.json, a separate file (that one's about players; this one
// is entirely about the team's own results and league standing).
export function teamRecordPath(league: League): string {
  return path.join(dataDir(), league, TEAM, "team_record.json");
}
