# wingdex

Free, public fan-analytics site for the Detroit Red Wings (NHL), and
later Detroit Clutch (PWHL). A casual fan checks the eye test against
the numbers. $0 cost, no backend, no secrets, no runtime fetching: a
Python pipeline writes validated JSON to `data/`; an Astro + TypeScript
static site reads those files at build time; GitHub Pages hosts the
result (not wired up yet -- see Open items).

## Stack

- **Pipeline** (`pipeline/`): Python, `uv`-managed. `wingdex_pipeline`
  package, pytest, ruff.
- **Site** (`site/`): TypeScript, Astro, static output only (no React/
  client JS by design). ajv for build-time schema validation. vitest.
- **Automation**: GitHub Actions (nightly, idempotent) + GitHub Pages.
  Not yet built (Phase 4).

## Standing rules

- **Do not commit.** The owner commits himself. Add no AI attribution
  anywhere unless he asks for it in that exact session.
- **API politeness.** No live calls without an explicit budget for that
  task. 1 req/sec, honest User-Agent (`http.py`'s `USER_AGENT`), never
  mimic browser headers. If a shape breaks, stop and report.
- **Fail closed.** Bad or missing data fails the run/build. The one
  carve-out: a career-baseline fetch failure is non-blocking (see
  `metrics/career.py`) so one broken endpoint doesn't take the whole
  site stale.
- **Tests and ruff must pass.** `cd pipeline && uv run pytest && uv run
  ruff check .`; `cd site && npm test`. Stop and report when blocked.
  Don't gold-plate -- match existing scope, don't add unrequested
  features.
- **Never invent fields, stats, or endpoints.** The NHL and PWHL
  (HockeyTech) APIs are unofficial and undocumented. Record observed
  shapes in `docs/DATA-SOURCES.md`; write code against what was
  actually observed, not assumption.
- **Honest statistics, taught in plain language.** Minimum-sample
  thresholds, position-based peer pools, noise-gated trends. Never
  present a noisy number as a verdict. First use of a stat concept
  (per-60, percentile, z-score, regression to the mean) in a reply
  gets a 2-3 sentence plain-language explanation.

## Where things live

- `config/leagues.json`, `config/labels.json` -- hand-maintained,
  committed. Republished verbatim to `data/league_capabilities.json` /
  `data/labels.json` by the pipeline; the site only ever reads the
  `data/` copies.
- `data/schema/*.schema.json` -- the pipeline/site contract. Both sides
  validate against the same files.
- `data/nhl/` -- gitignored, local pipeline output (games, peers,
  players, career, team_summary). Regenerate with `uv run
  wingdex-pipeline run --source fixtures` (offline) or `--source live`.
- `pipeline/wingdex_pipeline/` -- `cli.py` (entry point), `ingest.py`,
  `peers.py`, `sources/nhl.py` (API client), `metrics/` (rates,
  percentiles, trend, form, style, career, player_metrics,
  team_summary), `completeness.py`, `migrations.py`, `schema_version.py`.
- `site/src/pages/` -- `index.astro` (home: team overview, no analysis
  on this page by design), `players/index.astro`, `players/[id].astro`.
  `lib/data/` -- validate-then-cache loaders. `lib/format/` -- pure
  display-text helpers (unit tested, no stat logic). `sample-data/` --
  committed fixture snapshot for a zero-Python-setup build/test
  (`WINGDEX_DATA_DIR=./sample-data`).
- `docs/DATA-SOURCES.md` -- observed API shapes, endpoints, quirks,
  source of truth, kept short. `docs/ROADMAP.md` -- deferred work, plus
  the nightly-automation contract and provenance/`data`-branch plan.
  `docs/METRICS.md` -- home page overview, data limitations, and every
  player-page stat explained in plain language (moved out of README.md
  2026-12-18 to keep it short). `docs/ARCHITECTURE.md` -- repo layout,
  the pipeline/site contract, HTTP client hygiene. `docs/CLI.md` --
  exploring the data locally (`inspect`, DuckDB, `jq`).

## Key design decisions

- **Per-game headline, per-60 detail.** A skater's page leads with
  plain per-game counts; per-60 (ice-time-adjusted) is the secondary
  line. Form/style tags and the headline badge are computed off per-60
  only, never per-game.
- **Percentiles within position pools.** Forwards (C/L/R combined),
  defense, goalies are separate pools -- never compared cross-position.
  Display expands `L`/`R` to "LW"/"RW" (`config/labels.json`'s
  `positions` section); stored codes stay raw (C/L/R/D/G).
- **Noise-gated trends.** A last-10-games rolling window is modeled as
  Poisson (counts) or binomial (save %) to estimate its own sampling
  noise; a direction is only assigned when the gap clears
  `NOISE_THRESHOLD_SE_MULTIPLIER` (2.0) standard errors. Below a
  minimum event count, the honest status is "too few events to call a
  trend," never a computed "no clear change." See `metrics/trend.py`'s
  module docstring for the full reasoning.
- **"Last 10 games" = the player's own last up to 10 games with this
  team** (`own_games[-ROLLING_WINDOW_GAMES:]` in `player_metrics.py`),
  never the team's last 10 on the schedule and never a calendar window.
- **Career baseline: name-filtered, canonical clause order.** The NHL
  stats/rest API rejects a `playerId`-filtered career query; the fix
  filters by `skaterFullName`/`goalieFullName` via `likeIgnoreCase`,
  clauses sorted alphabetically by field name. See `docs/DATA-SOURCES.md`
  1.9.3.
- **Locked style/form thresholds** (owner-approved 2026-12-17, real
  DET data): see `config/labels.json`'s top-level `$comment`. One
  exception still provisional: `defensive_black_hole`'s -1.0 goals/60
  ceiling (only 2 real examples all season) -- don't treat as final.

## Running things

```sh
cd pipeline && uv sync --extra dev
uv run wingdex-pipeline run --source fixtures   # offline
uv run pytest && uv run ruff check .
```

```sh
cd site && npm ci
npm run dev     # reads ../data by default
WINGDEX_DATA_DIR=./sample-data npm run dev   # no pipeline run needed
npm test        # build + vitest + external-ref scan
```

## Open items

- Fights/badges -- "Ready to rumble!" -- never built.
- Phase 4: nightly GitHub Actions schedule, the planned `data` branch
  publish, and Pages deploy.
- Styling pass v1 done (2026-12-18): CSS variables (color/spacing/type
  scale) in `site/src/styles/global.css`, a site header + real skip
  link on every page, card-based leaders/form lists, percentile bars.
  Still worth a second pass before public launch (colors/spacing are a
  first cut, not final).
- Public-launch checklist: validate `defensive_black_hole`'s threshold
  against other teams' real data before calling it final.
- PWHL / Detroit Clutch: Phase 0 probe only (`docs/DATA-SOURCES.md`
  section 2/3); no ingestion pipeline exists.
