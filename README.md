# wingdex

A free, public fan analytics site for the Detroit Red Wings (NHL), and
eventually the Detroit Clutch (PWHL). It's meant to let a casual fan check
their eye test against the numbers: how is a player performing, how does
she or he compare to others at his or her position, and is she or he trending up or down.

**This is an unaffiliated fan project.** It has no connection to the NHL,
the Detroit Red Wings, the PWHL, the Detroit Clutch, or any of their
rights holders. It uses unofficial, undocumented public APIs (see
[`docs/DATA-SOURCES.md`](docs/DATA-SOURCES.md)) and displays no team or
league logos or hotlinked images -- text only.

The site shows a different on-page brand depending on which league
you're looking at: **Wingdex** for the NHL (Red Wings) pages, **ClutchStack**
for the PWHL (Detroit Clutch) pages -- two views of this one project, not
two separate sites. The repo name and every URL path are always
`wingdex` regardless of which brand is showing (e.g.
`https://<org>.github.io/wingdex/` for NHL pages,
`https://<org>.github.io/wingdex/clutch/` for PWHL). Both brands' display
text lives in `config/leagues.json`'s per-league `brand` block (name/
wordmark/tagline), read by the site via `site/src/lib/brand.ts`'s
`brandFor(league)` -- see `docs/ARCHITECTURE.md` for the full picture.

Total running cost is $0: GitHub Actions (free tier) for the nightly
pipeline, GitHub Pages for hosting, no paid APIs, no servers, no secrets.

> **Status:** Phase 1 (pipeline), Phase 2 (per-player metrics), Phase 3
> (the site -- see "Run it locally" below), and Phase 4 (nightly GitHub
> Actions automation + GitHub Pages deployment, `.github/workflows/
> nightly.yml`) are all built. See `docs/PAGES-LAUNCH.md` for the
> owner's own manual launch steps (creating the private state repo,
> secrets, enabling the schedule) -- those are the one piece that's
> still an owner action, not code.

*(Screenshot placeholder -- add once the site exists in Phase 3.)*

## How it fits together

A Python pipeline (`pipeline/`) fetches finished Red Wings games and
league-wide peer tables from the NHL's unofficial API, computes
per-player season/rolling/career stats, and writes validated JSON under
`data/`. A static Astro site (`site/`) only ever reads those files at
build time -- no live API calls, no backend, no secrets -- to render a
team home page (standings, team vitals, recent/upcoming games, no
predictions), a Leaders page (season leaders and form-tag highlights,
no analysis), and a page per player (per-game stats, a last-10-games
box score, percentile ranks against position peers, trend, career
comparison, form tags, and style archetype). See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
for the full repo layout and the pipeline/site contract, and
[`docs/METRICS.md`](docs/METRICS.md) for how every stat on a player page
is computed and what it does and doesn't claim.

PWHL/Detroit Clutch ingestion and site support are both built (the same
pipeline/schema/site code paths serve `--league nhl` and `--league pwhl`,
league-agnostic by design -- see "Adding a new league" in
`docs/ARCHITECTURE.md`); a few PWHL-only gaps remain (no career
baseline, no team vitals) and are tracked in `CLAUDE.md`'s Open items,
not here.

## Run it locally

**Pipeline** (`pipeline/`, Python + [uv](https://docs.astral.sh/uv/)):

```sh
cd pipeline
uv sync --extra dev
uv run wingdex-pipeline run --source fixtures         # offline, safe to run anytime
uv run wingdex-pipeline run --source live --team DET  # real NHL API, ~1 req/sec, rate-limited + capped
uv run wingdex-pipeline canary --source live          # on-demand: do the API shapes still match?
uv run wingdex-pipeline inspect list                  # read-only: plain-text tables from data/ already on disk
uv run pytest && uv run ruff check .
```

**Site** (`site/`, TypeScript + Astro):

```sh
cd site
npm ci
npm run dev                                   # http://localhost:4321, reads ../data by default
WINGDEX_DATA_DIR=./sample-data npm run dev    # no pipeline run needed -- committed fixture snapshot
npm run build     # astro build -> site/dist/
npm run check     # astro check: TypeScript + template typechecking
npm test          # build, then vitest, then the external-reference scan
```

Requires Python 3.12+ with uv, and Node.js >=22.22. See
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) "Environment notes" for
exact verified versions, and [`docs/CLI.md`](docs/CLI.md) for read-only
ways to explore the data (`wingdex-pipeline inspect`, DuckDB, `jq`)
without a server.

## Fail closed

Bad or missing data must fail the pipeline run or the site build, never
render silently from partial data: the pipeline validates every file it
writes against `data/schema/*.schema.json` before writing it, and the
site validates against those exact same schema files before rendering
anything -- a missing file, a failed validation, or a `schema_version`
the site doesn't support all throw and fail the whole build. The one
deliberate exception is a career-baseline fetch failure, which is
non-blocking so one broken endpoint doesn't take the whole site stale
(see `docs/METRICS.md` "Season vs. career baseline"). See
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the rest of the
contract: HTTP client hygiene, the on-demand contract canary, and what
"fails closed" means on the site side.

## Links

- [`docs/DATA-SOURCES.md`](docs/DATA-SOURCES.md) -- observed API shapes, endpoints, quirks: source of truth for what the NHL/PWHL APIs actually return
- [`docs/METRICS.md`](docs/METRICS.md) -- home page overview, data limitations, and every player-page stat explained in plain language
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) -- repo layout, the pipeline/site contract, HTTP client hygiene, environment notes
- [`docs/CLI.md`](docs/CLI.md) -- exploring the data locally: the `inspect` CLI, DuckDB, and `jq`
- [`docs/OPERATIONS.md`](docs/OPERATIONS.md) -- running `scripts/refresh.sh` (manual, launchd, cron/systemd, or GitHub Actions), the status file, logs, exit codes, call-budget derivation, and the private-companion-repo state design
- [`docs/PAGES-LAUNCH.md`](docs/PAGES-LAUNCH.md) -- the GitHub Actions workflow's design and the owner's manual GitHub Pages launch steps
- [`docs/ROADMAP.md`](docs/ROADMAP.md) -- deferred work
- [`CLAUDE.md`](CLAUDE.md) -- standing rules and conventions for anyone (human or AI) working in this repo
