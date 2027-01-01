# Repo layout and architecture

Moved out of the main README (2026-12-18) to keep that file short --
see README.md "Links" for the pointer back here. Nothing in this file
was rewritten in the move.

## Repo layout

```
wingdex/
  config/
    leagues.json              # hand-maintained: per-league capabilities + stat menu + brand + project_slug (COMMITTED)
    labels.json               # hand-maintained: form tag / style archetype display text (COMMITTED)
  data/
    schema/                   # JSON Schema files -- the pipeline/site contract (COMMITTED)
    league_capabilities.json  # published copy of config/leagues.json (gitignored -- regenerate locally)
    labels.json               # published copy of config/labels.json (gitignored -- regenerate locally; read by the site)
    nhl/
      det/games/<game_id>.json       # one file per finished DET game (gitignored -- regenerate locally)
      det/team_summary.json          # home page data: leaders + form highlights (gitignored -- regenerate locally; see `docs/METRICS.md` "Home page: team overview")
      peers/skaters-<season>.json    # league-wide skater peer table (gitignored -- regenerate locally)
      peers/goalies-<season>.json    # league-wide goalie peer table (gitignored -- regenerate locally)
      players/<player_id>.json       # one file per player: season rank + rolling trend + form tag + career comparison + style archetype (gitignored -- regenerate locally)
      career/<as_of_season>/<player_id>.json  # one file per player per season: ratio-of-sums baseline across prior seasons (gitignored -- regenerate locally; immutable within a season, rebuilt at rollover or on a schema_version bump)
  docs/
    DATA-SOURCES.md           # observed API schemas, endpoints, quirks -- source of truth
    ROADMAP.md                # deferred work, and the $0/static/secret-free constraint it must fit
  pipeline/                   # Python: the only thing that writes to data/
    wingdex_pipeline/
      cli.py                   # `wingdex-pipeline run|inspect|canary ...` -- see README.md "Run it locally" / `docs/CLI.md`
      inspect.py                # read-only local data exploration (no network, no writes) -- used by `inspect` subcommands
      contract_canary.py        # shape checks per endpoint + on-demand live canary -- used by `canary` subcommand
      http.py                  # rate-limited, polite HTTP client
      io_paths.py               # single place defining where files live under data/
      league_config.py          # loads/validates config/leagues.json, publishes it
      labels_config.py          # loads/validates config/labels.json, resolves tag->display text, publishes it
      schema_version.py         # CURRENT_SCHEMA_VERSION -- shared staleness guard for reused-across-runs files (career baselines)
      models.py                 # typed records + TOI parsing + per-60 math
      schema_validate.py        # jsonschema wrapper used by every writer
      ingest.py                 # per-game ingestion (idempotent)
      peers.py                  # league-wide peer table build (always refreshed)
      sources/nhl.py            # NHL API client (live + fixture-backed) + parsing
      metrics/
        rates.py                 # ratio-of-sums rate math (season-with-team + rolling window)
        percentiles.py           # mean-rank percentile within a qualifying position pool
        trend.py                 # rolling-vs-season noise threshold (within-player SE) + category-based wording
        form.py                  # "On fire"/"Ice cold" -- percentile extreme + cleared trend direction, together
        style.py                 # "Offensive menace"/"Defense first"/etc. -- three-axis rule cascade, season + last10
        career.py                 # season-vs-career-baseline noise threshold (combined SE) + non-blocking fetch/write
        player_metrics.py        # orchestration: builds + writes one file per player, per-game + per-60 stats
        team_summary.py          # home page data: leaders (peer tables) + form highlights (player docs' headline_form)
    tests/
      fixtures/nhl/             # small, real, trimmed API response subsets (COMMITTED)
      test_label_stability.py  # simulated label-flip-rate regression check for metrics/trend.py
      test_career.py            # metrics/career.py: baseline building, status gates, non-blocking fetch design
      test_form.py               # metrics/form.py: percentile + trend-direction gating, tag thresholds
      test_style.py              # metrics/style.py: archetype rule cascade, season/last10 status gating
      test_inspect.py           # `inspect.py`'s formatting/lookup logic
      test_contract_canary.py   # contract_canary.py: fixture-shape checks + live-canary plumbing
      test_nhl_query_builder.py # golden test: query builder matches the confirmed-working request
      test_team_summary.py     # metrics/team_summary.py: leader floors, form-list filtering/ordering, empty states
      test_*.py                 # 418 tests, no network
  .cache/                      # gitignored; local-only raw API responses for debugging
  site/                        # TypeScript: Astro, static site build -- the only thing that READS data/
    sample-data/                # committed snapshot of fixture-based output (COMMITTED) -- see README.md "Run it locally"
    src/
      lib/
        data/                    # loadPlayers.ts / loadLabels.ts / loadTeamSummary.ts -- validate-then-cache loaders
        validation/              # ajv wrapper + DataContractError (every failure fails the whole build)
        format/                  # pure text/tier helpers (trend/career/form/style/percentile/toi/last10Window/perGameStats) -- unit tested
      types/                     # TS types mirroring data/schema/*.schema.json
      pages/                     # thin per-league route wrappers only (2026-12-23 split, routes added by the
                                 #   team-home-page task, 2026-12-30): index.astro (TEAM page, was Leaders until
                                 #   this task)/leaders/index.astro (the former home page's own route, moved
                                 #   here)/lines/index.astro/trending/index.astro/players/index.astro/
                                 #   players/[id].astro (NHL, un-prefixed) and the same six under clutch/ (PWHL).
                                 #   Each wrapper just calls its shared page component with a `league` prop --
                                 #   see components/pages/. No analysis on the Leaders/Team pages still holds by
                                 #   design (TeamHomePage reads team_record.json -- standings/vitals/results/
                                 #   upcoming games, already computed by the pipeline -- plus the TOP ENTRY of
                                 #   each of team_summary.json's existing leader lists for its compact team-
                                 #   leaders strip, same "pipeline computes, site reads" rule).
      components/pages/          # TeamHomePage/LeadersPage/LinesPage/TrendingPage/PlayersIndexPage/
                                 #   PlayerPage.astro -- the actual shared page content every pages/*.astro
                                 #   route wrapper renders
      components/                # Layout, Footer, LeaderList, FormList, StatRow, StyleBars, FormChip, DeploymentSection,
                                 #   DeploymentScopeBlock (the "Deeper look" compact stat grid, 2026-12-23), LinesCard,
                                 #   LineEffectivenessCard
    scripts/check-external-refs.mjs  # the external-resource build-output scan (also a vitest-imported module)
    tests/                       # vitest: validation, team-summary, per-game pairing, last10 window, career/trend/form status text, the scan
```

### How the pipeline/site boundary works

The pipeline is the only thing that writes under `data/`. Every file it
writes is validated against a schema in `data/schema/` before being
written; the site validates against the exact same schema files when it
reads them (`site/src/lib/validation/ajv.ts`), so a pipeline bug and a
site bug are caught by the same contract instead of silently disagreeing
with each other -- see "Site build: fail-closed validation" below for what fails
closed. The site never reads `config/` directly -- anything it needs
from `config/leagues.json` (stat labels, categories, caveats) is
republished to `data/league_capabilities.json` by the pipeline first (the
site doesn't currently read this file at all -- every stat's label/
caveat/category is already embedded per-player in
`data/nhl/players/<id>.json`), and the same goes for `config/labels.json`
(the longer "why this label" text for form tags and style archetypes,
which the player doc deliberately only carries a short label for) via
`data/labels.json`, which the site DOES read. As of 2026-12-17 the site
reads only pipeline-published data -- there is no longer any
hand-maintained, site-facing file outside `config/` (the removed
`data/lines.yml` was the one exception; the home page is now fully
pipeline-computed, see `docs/METRICS.md` "Home page: team overview").
This contract is unaffected by what's committed to this branch's git
history (see `docs/ROADMAP.md`'s "Provenance and the planned `data` branch" section) -- it's
about what's on disk under `data/` when the site builds, whether that
came from a local pipeline run or a checkout of the `data` branch.

### Two on-page brands, one project (2027-01-01)

The site shows a different on-page brand per league -- **Wingdex** for
NHL pages, **ClutchStack** for PWHL (Clutch) pages -- but the repo name
and every GitHub Pages URL path stay `wingdex` always, regardless of
which brand a given page shows. These are three genuinely different
things that used to be conflated under one site name
(`site/src/config/site.ts`'s old `SITE_NAME` constant, removed this
task):

- **`config/leagues.json`'s top-level `project_slug`** ("wingdex") --
  the repo/URL identity. Never varies by league. Also the source of the
  pipeline's honest User-Agent product token (`league_config.py`'s
  `project_slug()`, read by `http.py`'s `_build_user_agent`) -- a
  rename is now a one-line config edit, not a code change, in either
  place.
- **Each league's own `brand` block** (`config/leagues.json`'s
  `leagues.nhl.brand` / `leagues.pwhl.brand` -- `name`/`wordmark`/
  `tagline`) -- the on-page brand. Read by the site's
  `site/src/lib/brand.ts`'s `brandFor(league)` for the header wordmark,
  every page's `<title>`, the meta description, and the footer.
- **Each league's `display_name`** (already existed) -- the league's
  own real name ("National Hockey League"), unrelated to either of the
  above.

Both leagues' `brand` copy is hand-maintained config, republished
verbatim to `data/league_capabilities.json` the same way the rest of
`config/leagues.json` already is -- the site never hardcodes brand text
anywhere. `config/labels.json`'s footer/about copy stays deliberately
brand-agnostic text (per that schema's own description); a page
composes the brand name alongside that text at render time instead.

### Adding a new league (e.g. the Clutch/PWHL)

The capability model in `config/leagues.json` was built to make this
additive, not a rewrite:

1. Add a `pwhl` ingestion module at `pipeline/wingdex_pipeline/sources/pwhl.py`
   (there's already a real, validated placeholder entry for `pwhl` in
   `config/leagues.json` with `status: "probed_only"` -- flip it to
   `"active"` once real ingestion exists).
2. Fill in `config/leagues.json`'s `pwhl.stat_definitions` with whatever
   PWHL data actually supports -- **not** a copy of the NHL list. Phase 0
   probing (`docs/DATA-SOURCES.md` section 3) confirmed PWHL has no
   per-game skater TOI and no giveaways/takeaways at all, so a PWHL
   skater can't get a per-60 rate stat at game granularity the way an NHL
   skater can. The schema will accept whatever subset is real; it won't
   accept an invented one, because every `stat_definitions` entry needs
   the same rankable/comparability/caveat fields the NHL ones have.
3. Nothing in `data/schema/*.json` needs to change -- `league` is already
   a field on every document, and position groups are already
   per-league config (PWHL's `LW`/`RW`/`LD`/`RD` codes are already mapped
   in `config/leagues.json`, confirmed against real PWHL data during
   Phase 0).

## Environment notes

Verified live on 2026-12-15 -- don't assume these are still current by
the time you read this; check before reporting a mismatch as a bug.

- **Python 3.12 or newer.** Developed and tested against 3.12.1; the
  current latest stable CPython release is 3.15.3 and should also work
  (`requires-python = ">=3.12"` in `pipeline/pyproject.toml`).
- **[uv](https://docs.astral.sh/uv/)** for dependency management and
  running the pipeline (tested with uv 0.12.3). Plain `pip install -e
  ".[dev]"` into a venv works too if you'd rather not use uv -- there's
  nothing uv-specific in the code, just in the commands below.
- **Node.js >= 22.22.0** for the site (`site/`). Verified locally on
  2026-12-17 against Node 22.23.3 / npm 12.2.0. `site/package.json` pins
  `astro@7.4.1`, not the latest published Astro (7.5.2) -- 7.5.0+ requires
  Node >=22.23.4, one patch newer than was available in this environment;
  7.4.1 is the newest Astro release that still only requires >=22.22.0.
  If your Node is >=22.23.4, you can bump the `astro` pin in
  `site/package.json` to pick up that patch (it only fixes two moderate
  `npm audit` findings in dependencies this site's build doesn't exercise
  -- see README.md "Run it locally" below). No other Node-version-specific
  code exists.

## HTTP client hygiene


`pipeline/wingdex_pipeline/http.py`'s `RateLimitedSession` is what every
live call goes through, and it's built for running unattended every
night, not just for a one-off local run:

- **A hard per-run call budget** (`max_calls_per_run`, default 300) --
  bug containment, not a tuning knob. A real run is on the order of
  dozens of calls; hitting 300 means something is looping and the run
  stops instead of hammering the API.
- **A circuit breaker**: after 3 consecutive 429/5xx responses (or
  connection errors), the session refuses all further requests for the
  rest of the run. Repeated server errors are treated as "something's
  wrong upstream," not a blip to push through.
- **Exponential backoff with jitter** on retryable failures (429, 5xx,
  timeouts, connection errors), up to 3 retries, honoring a
  `Retry-After` header when the server sends one instead of guessing.
- **Explicit timeouts** (15s default) on every request.
- Non-retryable 4xx responses (404, etc.) raise immediately with no
  retry -- that's a real problem, not a transient one.

All of this is tested in `pipeline/tests/test_http.py` against a fake
`requests.Session.get` (no real network, no flaky-timing tests).

### Nightly call-budget implication (shot-location zones, 2026-12-22)

`ingest_team_shots` (`ingest.py`) adds **one extra live call per
finished game** beyond the existing boxscore fetch -- a second fetch of
the gamecenter play-by-play endpoint, used only to build the shot-
location zones (`metrics/shots.py`). This roughly **doubles the
per-game live-call cost** of a nightly run for NHL: a night with one
new finished DET game now costs ~2 calls for that game (boxscore +
play-by-play) instead of 1, on top of the existing per-run overhead
(schedule, league-wide peer refresh, any new career-baseline fetches).
Still well inside `RateLimitedSession`'s 300-call default budget for
any realistic one-night gap between runs (even a multi-day gap with
several missed games stays in the low dozens of calls). PWHL has its
own, separate shot-event ingestion now (see the next subsection) --
this doubling describes NHL's `ingest_team_shots` specifically.

A one-time backfill (fetching play-by-play for every already-ingested
game that predates this feature) was run once, live, under an
owner-authorized budget, rather than waiting for those older games to
naturally re-trigger a fetch (they never will -- `ingest_team_shots`
is idempotent per game, same as every other per-game fetch in this
pipeline, so a game missing a shots file only gets one on the next run
that doesn't already skip it).

### Nightly call-budget implication (PWHL shot events, 2026-12-23)

`ingest_pwhl_team_shots` (`ingest.py`) adds **one extra live call per
NEW finished PWHL game** -- a fetch of
`?feed=gc&tab=pxpverbose&game_id=<id>` (`docs/DATA-SOURCES.md` 2.13),
used to build both the orientation-free shot-summary table and (new
this round) real shot-attempt data for forward-trio line
effectiveness. `finished_game_ids` is passed in from the caller's
already-resolved `ingest_pwhl_team_games` result rather than
independently re-deriving a season/team/schedule lookup, so this costs
exactly +1 call per new game, never +3 more to re-resolve what the
same run's own game ingestion already resolved. Already-ingested games
are skipped (idempotent, same contract as every other per-game fetch
in this pipeline) -- a bad/missing shots file's fix is "delete and
rerun," never an auto-migration, same precedent shift files already
established. The one-time real rollout of this feature (3 real
finished Clutch games on file this season) cost exactly 1 live call
total -- a schedule re-check to confirm no 4th game had been played
since a prior day's probe, after which the 3 games' actual shot data
was populated by replaying already-cached raw bytes from that same
probe, spending nothing further.

### Nightly call-budget implication (linemates/lines, 2026-12-22)

`ingest_team_shifts` (`ingest.py`) adds, per new finished NHL game,
**one call to the shift-chart API** (`shiftchart_api`, the primary
path) **or, when that endpoint hasn't published yet, two calls to the
legacy HTML report** (one per team side) -- but the HTML fallback is
now confirmed **dead** (every attempt 404s, `docs/DATA-SOURCES.md`
1.10.5), so in practice a game inside the shift-chart API's lag window
costs 1 failed call and is marked unavailable, retried automatically
on a later run once the primary endpoint catches up, rather than 2
calls against a working fallback. For PWHL, `enrich_pwhl_games_with_
shifts` already made a second fetch per game for skater TOI
(`gameshifts`) before this phase -- this phase adds no NEW PWHL call,
it only adds a local parse of a response already being fetched (real
per-interval shift reconstruction, not just the TOI totals this call
already existed for). Deployment/line computation itself
(`metrics/lines.py`) makes **zero live calls** -- it only aggregates
shift documents already written to disk, the same "compute from
what's already ingested" pattern `team_summary.py`/`player_metrics.py`
already use.

The one-time real rollout of this feature (62 live calls total against
an owner-authorized 60-call cap, overage accepted after the fact -- see
`docs/DATA-SOURCES.md`'s Phase 3 log entry for the full breakdown) is
the only large batch this feature has needed or will routinely need
again: going forward, a normal night adds at most 1-2 shift calls per
newly-finished NHL game (PWHL: 0 new calls), well inside the existing
300-call default budget. The real, lasting cost of this phase isn't a
call-budget risk -- it's that a meaningful fraction of NHL games will
likely **never** get real shift data under current real-world API
behavior (the dead fallback has no known replacement), a permanent
data-coverage gap this project can't engineer its way around, only
report honestly (see `docs/METRICS.md`'s "Deployment / linemates"
section).

## On-demand contract canary

```sh
uv run wingdex-pipeline canary --source live
```

Makes 7 cheap, single-row live calls -- one per report type **and**
query shape this pipeline depends on, checked separately (the
league-wide shape `peers.py` uses, and the playerId-filtered shape
`metrics/career.py` uses, for each of skater/summary, skater/realtime,
goalie/summary, plus one boxscore call) -- and checks the response
shape against what `peers.py`/`metrics/career.py` actually read: a
loud, specific "field X is missing from endpoint Y" instead of a bare
`KeyError` deep in a stack trace, AND -- because the two query shapes
are checked separately -- a clear answer to "which shape broke" (see
`docs/DATA-SOURCES.md` 1.9 for a real case where they broke, and got
fixed, independently of each other). Not part of `run` (never spend
extra live calls on this every night); run it by hand when you want an
early signal, e.g. if a nightly run starts failing and you want to know
whether it's a shape change before digging further. See
`contract_canary.py` and `docs/DATA-SOURCES.md` 1.9.


## Site build: fail-closed validation

**What fails closed, and why.** Every page read is validated against
`data/schema/*.schema.json` with [ajv](https://ajv.js.org/) at build time
(`src/lib/validation/ajv.ts`) -- the exact same schema files the pipeline
validates against before writing, so the two sides of the contract can
never silently disagree. A missing file, a file that fails schema
validation, or a player/team-summary doc whose `schema_version` is older
than what the site supports (`src/lib/schemaVersion.ts`) all **throw and
fail the whole build** -- there is no code path that renders a page from
partial or invalid data. See `site/tests/validation.test.ts` and
`site/tests/team-summary.test.ts`.

## Site data directory: real vs. sample

**Pointing at real vs. sample data.** By default the site reads
`../data` -- whatever the pipeline has actually written to disk locally
(see README.md "Run it locally"; run it at least once with
`--source fixtures` or `--source live` first, or `npm run dev`/`build`
will fail closed with a clear "players directory does not exist"
error). To build or test the site with **no pipeline run at all**, point
it at the committed sample dataset instead:

```sh
WINGDEX_DATA_DIR=./sample-data npm run dev    # or: npm run build
```

`site/sample-data/` is a small, committed snapshot generated from the
pipeline's own committed test fixtures (the same 7 real-but-trimmed
players as `pipeline/tests/fixtures/nhl/`, plus the team summary built
from them) -- regenerate it by running
`uv run wingdex-pipeline run --source fixtures` from `pipeline/` and
copying `data/labels.json`, `data/nhl/players/*.json`, and
`data/nhl/det/team_summary.json` over the matching `site/sample-data/`
paths, the same way it was built originally. It exists so a fresh clone
can run `npm ci && WINGDEX_DATA_DIR=./sample-data npm test` and get a
working build with zero Python setup.

## Site-only conventions

- **Percentile tiers ("elite" / "above average" / ...) are a site-only
  convention** (`src/lib/format/percentileTier.ts`), not part of the data
  contract -- mirrors `pipeline/wingdex_pipeline/inspect.py`'s own
  provisional CLI tiers, whose comment explicitly leaves this choice to
  the site. The schema only ever stores the numeric percentile.
