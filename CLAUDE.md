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
- `data/nhl/`, `data/pwhl/` -- gitignored, local pipeline output (games,
  peers, players, team_summary; `career/` is NHL-only -- PWHL has no
  career-baseline endpoint wired up and `capabilities.career` is false
  for it, even though `rate_form`/`style` are now true, see Open
  items). Regenerate with `uv run wingdex-pipeline run --league nhl
  --source fixtures` (offline) or `--source live`; swap `--league pwhl`
  for the Clutch (`--team` defaults to `DET` either way). To bring
  already-written derived data up to a new `CURRENT_SCHEMA_VERSION`
  without a live refetch: `uv run wingdex-pipeline migrate-career-
  baselines` bridges career-baseline files in place (offline, see
  `migrations.py`); player-metrics/team-summary docs have no such
  migration command since they're fully rewritten every run anyway --
  recompute them by calling `metrics.player_metrics.
  compute_and_write_player_metrics` + `metrics.team_summary.
  compute_and_write_team_summary` directly against whatever's already
  on disk (games/peers unchanged), skipping `ingest_team_games`/
  `refresh_league_peers` entirely when there's nothing new to fetch.
- `pipeline/wingdex_pipeline/` -- `cli.py` (entry point, `--league
  nhl|pwhl`), `ingest.py`, `peers.py`, `sources/nhl.py` + `sources/
  pwhl.py` (API clients -- PWHL's feed is JSONP-wrapped on some calls
  and plain JSON on others, see `docs/DATA-SOURCES.md` 2.2; `sources/
  pwhl.py` also owns `gameshifts` parsing, the separate per-game
  skater-TOI fetch merged into each game document by `ingest.py`'s
  `enrich_pwhl_games_with_shifts`, see `docs/DATA-SOURCES.md` 2.11),
  `league_config.py` (per-league capability/config lookups),
  `metrics/` (rates, percentiles, trend, form, style, career,
  player_metrics, team_summary), `completeness.py` (fail-closed
  invariants -- schedule-vs-disk game-id reconciliation, per-player
  games-played reconciliation against the league peer table, and, as
  of Phase C, two PWHL-specific checks: per-game skater-TOI
  plausibility against a goalie-TOI game-length proxy, and per-player
  season-TOI reconciliation against the league peer table's own
  aggregate -- the latter two are soft warnings until a large
  threshold, not fail-closed by default; see that module's docstring
  for the exact bands), `contract_canary.py`, `migrations.py`,
  `schema_version.py`.
- `site/src/pages/` -- thin per-league route wrappers only:
  `index.astro`/`players/index.astro`/`players/[id].astro` (NHL, at the
  un-prefixed routes) and `clutch/index.astro`/`clutch/players/
  index.astro`/`clutch/players/[id].astro` (PWHL, under `/clutch/`).
  All the actual page content is shared, in `components/pages/`
  (`HomePage.astro`, `PlayersIndexPage.astro`, `PlayerPage.astro`),
  each taking a `league: "nhl" | "pwhl"` prop (`lib/paths.ts`'s
  `League` type) -- no analysis on the home page, by design, in either
  league. `lib/data/` -- validate-then-cache loaders, one per league
  where the underlying file is per-league (`loadPlayers`,
  `loadTeamSummary`), one shared otherwise (`loadLabels`,
  `loadLeagueCapabilities`/`leagueEntry`, for `config/leagues.json`'s
  republished capabilities -- `rate_form`/`style`/`career` (split from
  one combined `advanced_metrics` flag, Phase C), read by the shared
  page components to decide when to render an honest "not available
  for the PWHL yet" state instead of a list that can never populate --
  PWHL now has `rate_form`/`style` true, `career` still false, see Open
  items). `lib/format/` -- pure display-text helpers (unit tested,
  no stat logic). `lib/urls.ts` -- `homeHref`/`playersIndexHref`/
  `playerHref`, each `League`-aware (adds the `/clutch/` prefix).
  `components/InfoIcon.astro` -- the "(i)" affordance next to a label
  (pure CSS `:hover`/`:focus-within`, no script); its text comes from
  `config/labels.json`'s `info` block (stat concepts: percentile,
  trend, career, last_n_games, streak, data_limitations,
  leader_minimums) or, for per-stat caveats, `player_metrics.schema.
  json`'s `stat_entry.caveat` (unchanged -- that's still the one
  correct source for text that varies per stat/league). `config/
  site.ts` -- the one `SITE_NAME`/`SITE_TAGLINE` constant, read by
  `Header`/`Layout`/`Footer`. `sample-data/` -- committed fixture
  snapshot for both leagues, for a zero-Python-setup build/test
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
- PWHL / Detroit Clutch: pipeline done (Phase B, 2026-12-22); site
  integration done (Phase C/D, 2026-12-22) -- a CSS-only league-switch
  pill in the header (no JS, two real `<a>`s), `/clutch/` routes
  mirroring the NHL's (`/`, `/players/`, `/players/<id>/` vs.
  `/clutch/`, `/clutch/players/`, `/clutch/players/<id>/`), the
  required PWHL/HockeyTech footer attribution on Clutch pages only
  (`docs/DATA-SOURCES.md` 2.9.4). `rate_form`/`style` done too (Phase C,
  2026-12-22) via a second per-game fetch, `gameshifts`
  (`docs/DATA-SOURCES.md` 2.11) -- PWHL skaters now have real per-game
  TOI, so per-60 rates, rate-based last-N form, and style archetypes
  all work for PWHL exactly like NHL (same evaluators, same noise
  gates, not loosened for PWHL's smaller 3-game window -- with only 3
  games played most skaters still honestly show `limited_sample`/
  `insufficient_power`, not a fabricated verdict). `config/leagues.json`'s
  single `advanced_metrics` flag is gone, replaced by three finer
  flags -- `rate_form`/`style`/`career` -- true/true/true for NHL,
  true/true/false for PWHL. Honest "not available for the PWHL yet"
  states (never a silent gap) now only gate on `capabilities.career`
  (career comparison, the home page's standout-season/down-year lists);
  the home page's cooling-off list and every player-page style/rate-form
  section render real content for PWHL now, same per-player sample-size
  gating as NHL. **Still open: no PWHL career baseline.** A
  `?feed=modulekit&view=player&category=seasonstats&player_id=<id>`
  endpoint exists and was confirmed live (`docs/DATA-SOURCES.md`
  2.11.3/2.11.4) -- simpler than NHL's name-filtered workaround (direct
  `player_id` key) but carries no TOI, so a PWHL career *per-60*
  baseline would need per-season league-stats pulls layered on top, not
  this one endpoint alone. Not built this round. Home page is now a
  responsive card grid (`site/src/styles/global.css`'s `.card-grid`)
  and the player page a two-column layout (`.two-col-layout`) on wide
  screens; stat-concept prose moved out of the page body into `(i)`
  info icons (`InfoIcon.astro`, pure CSS/HTML, no script -- text lives
  in `config/labels.json`'s `info` block). Still open: an owner decision
  on the PWHL leader-list floor (`config/leagues.json`'s
  `pwhl.team_summary.min_games_played_for_leaders: 4`, marked
  "PROPOSED, not yet owner-locked" in its own comment).
- D5 (375/768/1280px responsive check): no headless browser is
  installed in this repo (no Playwright/Puppeteer) and none was added,
  so this was checked as a CSS/breakpoint audit against
  `global.css`'s `.card-grid` (2 cols at `min-width: 48rem` = 768px, 3
  cols at `min-width: 80rem` = 1280px) and `.two-col-layout` (2 cols at
  `min-width: 64rem` = 1024px) rather than real screenshots. Worth a
  real visual pass (e.g. Playwright, as a dev-only dependency) before
  public launch.
