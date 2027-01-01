# wingdex

Free, public fan-analytics site for the Detroit Red Wings (NHL), and
later Detroit Clutch (PWHL). A casual fan checks the eye test against
the numbers. $0 cost, no backend, no secrets, no runtime fetching: a
Python pipeline writes validated JSON to `data/`; an Astro + TypeScript
static site reads those files at build time; GitHub Pages hosts the
result via `.github/workflows/nightly.yml` (built -- see the CI-design
Open items entry below and `docs/PAGES-LAUNCH.md`; the owner's own
manual launch steps there -- private state repo, secrets, enabling the
schedule -- are the one piece still outstanding, not code).

## Stack

- **Pipeline** (`pipeline/`): Python, `uv`-managed. `wingdex_pipeline`
  package, pytest, ruff.
- **Site** (`site/`): TypeScript, Astro, static output only (no React/
  client JS by design). ajv for build-time schema validation. vitest.
- **Automation**: GitHub Actions (`.github/workflows/nightly.yml` --
  `schedule` + `workflow_dispatch`, canary/normal/catch-up modes) +
  GitHub Pages (deploy-on-success job). Calls `scripts/refresh.sh`
  rather than reimplementing it; pipeline state round-trips through a
  private companion repo (`scripts/state-{restore,save,init}.sh`) --
  see `docs/OPERATIONS.md` and `docs/PAGES-LAUNCH.md`.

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
  `enrich_pwhl_games_with_shifts`, see `docs/DATA-SOURCES.md` 2.11;
  `sources/nhl.py` owns the shift-chart API + legacy HTML-report
  parsing for NHL -- the HTML fallback is confirmed DEAD as of Phase 3,
  see 1.10.5), `ingest.py`'s `ingest_team_shifts` (NHL per-game shift
  ingestion, one call via `shiftchart_api` or, when that hasn't
  published yet, the now-dead HTML fallback -- marks that game
  unavailable rather than crash or guess), `league_config.py`
  (per-league capability/config lookups), `metrics/` (rates,
  percentiles, trend, form, style, career, player_metrics,
  team_summary, `deployment.py` + `lines.py` -- Phase 3, linemates/
  lines: real shift-overlap-derived line/PP-unit clustering and
  per-player deployment, scoped to games with shift data on disk only,
  never every game played -- see `docs/METRICS.md`'s "Deployment /
  linemates" section), `completeness.py` (fail-closed
  invariants -- schedule-vs-disk game-id reconciliation, per-player
  games-played reconciliation against the league peer table, and, as
  of Phase C, two PWHL-specific checks: per-game skater-TOI
  plausibility against a goalie-TOI game-length proxy, and per-player
  season-TOI reconciliation against the league peer table's own
  aggregate -- the latter two are soft warnings until a large
  threshold, not fail-closed by default; see that module's docstring
  for the exact bands), `contract_canary.py`, `migrations.py`,
  `schema_version.py`.
- `site/src/pages/` -- thin per-league route wrappers only, six per
  league as of the team-home-page task (2026-12-30): `index.astro`
  (the TEAM page -- standings/vitals/strengths-weaknesses/recent+
  upcoming games/a compact team-leaders strip; this used to be the
  Leaders page's own route before this task), `leaders/index.astro`
  (the former home page's player-leaderboards content, moved here),
  `lines/index.astro`, `trending/index.astro`, `players/index.astro`,
  `players/[id].astro` (NHL, un-prefixed) and the same six under
  `clutch/` (PWHL). All the actual page content is shared, in
  `components/pages/` (`TeamHomePage.astro`, `LeadersPage.astro`,
  `LinesPage.astro`, `TrendingPage.astro`, `PlayersIndexPage.astro`,
  `PlayerPage.astro`), each taking a `league: "nhl" | "pwhl"` prop
  (`lib/paths.ts`'s `League` type) -- no analysis on the Team or
  Leaders pages, by design, in either league (`TeamHomePage.astro`
  reads `team_record.json`, already fully computed by the pipeline's
  `metrics/team_record.py`, plus the top entry of each of
  `team_summary.json`'s existing leader lists for its own compact
  strip -- see `docs/METRICS.md`'s "Team record" section). A 5-tab
  sub-nav (`components/HomeSubNav.astro`: Team/Leaders/Lines/Trending/
  Players) renders on every one of those five list pages, league-aware
  via `lib/urls.ts`'s `homeHref`/`leadersHref`/`linesHref`/
  `trendingHref`/`playersIndexHref`. `lib/data/` -- validate-then-cache
  loaders, one per league where the underlying file is per-league
  (`loadPlayers`, `loadTeamSummary`, `loadTeamRecord`), one shared
  otherwise (`loadLabels`, `loadLeagueCapabilities`/`leagueEntry`, for
  `config/leagues.json`'s republished capabilities -- `rate_form`/
  `style`/`career` (split from one combined `advanced_metrics` flag,
  Phase C), read by the shared page components to decide when to
  render an honest "not available for the PWHL yet" state instead of a
  list that can never populate -- PWHL now has `rate_form`/`style`
  true, `career` still false, `team_vitals` still false too (team
  vitals, not career, see Open items). `lib/format/` -- pure
  display-text helpers (unit tested, no stat logic), including
  `rankTier.ts` (a team vital's rank -> top/middle/bottom-third tier +
  its own text label, never color alone). `lib/urls.ts` --
  `homeHref`/`leadersHref`/`playersIndexHref`/`linesHref`/
  `trendingHref`/`playerHref`, each `League`-aware (adds the `/clutch/`
  prefix); `homeHref` is the Team page's own URL, not Leaders'.
  `components/InfoIcon.astro` -- the "(i)" affordance next to a label
  (pure CSS `:hover`/`:focus-within`, no script); its text comes from
  `config/labels.json`'s `info` block (stat concepts: percentile,
  trend, career, last_n_games, streak, data_limitations,
  leader_minimums) or, for per-stat caveats, `player_metrics.schema.
  json`'s `stat_entry.caveat` (unchanged -- that's still the one
  correct source for text that varies per stat/league). `lib/brand.ts`
  -- `brandFor(league)`, reading each league's `brand` block
  (name/wordmark/tagline) off `data/league_capabilities.json` (itself
  republished from `config/leagues.json`'s per-league `brand`, plus a
  top-level `project_slug` -- always `"wingdex"`, the repo/URL identity,
  never league-specific). Replaces the old single, league-agnostic
  `site/src/config/site.ts` (`SITE_NAME`/`SITE_TAGLINE`, removed
  2027-01-01) -- see the two-brand-config entry near the end of this
  list. `sample-data/` -- committed fixture
  snapshot for both leagues, for a zero-Python-setup build/test
  (`WINGDEX_DATA_DIR=./sample-data`).
- `docs/DATA-SOURCES.md` -- observed API shapes, endpoints, quirks,
  source of truth, kept short. `docs/ROADMAP.md` -- deferred work, plus
  the nightly-automation contract and provenance/`data`-branch plan.
  `docs/METRICS.md` -- home page overview, data limitations, and every
  player-page stat explained in plain language (moved out of README.md
  2026-12-18 to keep it short). `docs/ARCHITECTURE.md` -- repo layout,
  the pipeline/site contract, HTTP client hygiene. `docs/CLI.md` --
  exploring the data locally (`inspect`, DuckDB, `jq`). `docs/OPERATIONS.md`
  -- running `scripts/refresh.sh` (manual/launchd/cron/systemd), the
  status file, logs, exit codes, call-budget derivation; see the Open
  items entry below for what that script does.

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
- **Phase 4: done (CI-and-public-launch task, 2026-12-30) -- see the
  dedicated entry near the end of this list for the full detail.**
  `.github/workflows/nightly.yml` (schedule + workflow_dispatch, calls
  `scripts/refresh.sh` rather than reimplementing it), a private
  companion repo for pipeline state (`scripts/state-{restore,save,
  init}.sh`, replacing the earlier `data`-branch-of-the-public-repo plan
  -- see `docs/ROADMAP.md`), and `docs/PAGES-LAUNCH.md` for the owner's
  manual launch steps are all built. `scripts/refresh.sh` itself (the
  one script that runs both leagues + recompute + an atomic site build/
  swap, runnable by hand or from a scheduler) predates this task -- see
  `docs/OPERATIONS.md`.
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
- Deployment/linemates (Phase 3, 2026-12-22): real shift-overlap-derived
  forward lines/defense pairs/PP units/per-player deployment, built
  for both leagues (`metrics/deployment.py` -- strength-state
  reconstruction, pairwise ice-time overlap, greedy line clustering,
  majority-vote strength-segment smoothing; `metrics/lines.py` --
  per-game aggregation across however many games actually have shift
  data, never assumed to be every game played). Site: a Deployment
  section on every skater's page, a Lines card on the home page, both
  via `config/labels.json`'s new `deployment`/`info.deployment` blocks
  (`DeploymentSection.astro`/`DeploymentScopeBlock.astro`/
  `LinesCard.astro`). `player_metrics.schema.json` gained `deployment`,
  `team_summary.schema.json` gained `lines`, `CURRENT_SCHEMA_VERSION`
  bumped 14 -> 15 (pure bookkeeping for `career_baseline.schema.json`,
  a new `migrate_any_role_baseline_v14_to_v15` bridge added per the
  established pattern); `site/src/lib/schemaVersion.ts` bumped to
  match. **Real, permanent limitation, not a bug**: NHL's legacy
  HTML-report shift fallback (the one that covers games still inside
  the primary shift-chart API's ~3-4 week lag -- `docs/DATA-SOURCES.md`
  1.10.2) is now confirmed DEAD (every attempt 404s, zero-call and
  one-call diagnosis found no fixable URL difference, see 1.10.5) --
  a real 2026-27 DET season has shift data for well under half its
  games (18 of 36 at this writing), in a scattered pattern, with no
  known path to backfill the gap. One game (`2026020066`) failed its
  own reconciliation check by 84 seconds (isolated to one player,
  Ben Chiarot, root cause not pursued further per owner direction) and
  stays permanently excluded -- the tolerance was never loosened. Every
  Deployment/Lines view says explicitly "based on N of M games with
  shift data, `<since date>` to `<through date>`"; "last N games" means
  the last N games THAT HAVE shift data (fixed in the forward-trio-
  effectiveness bump below -- it used to require the team's literal
  last N games by full schedule to all have shift data, which was
  almost never true), labelled with its own real dates and flagged
  when that window is older than the team's `latest_game_date`. This
  means NHL's last-N deployment view is usually available now (just
  often *stale*, which is now stated explicitly), where it used to be
  essentially always missing; PWHL's stays reliably current (no
  equivalent lag/fallback problem). PP-unit clustering constants
  (`MAX_PP_UNITS=2`, `PP_UNIT_SIZE=5`,
  `MIN_PP_TOI_SECONDS_FOR_UNIT_ELIGIBILITY=60`, in `metrics/lines.py`)
  are a first pass, not owner-locked against real data the way the
  style/form thresholds are. Zone starts and quality-of-competition
  were explicitly out of scope for this phase, per the original task.
- Line effectiveness (forward-trio shot-attempt share, 2026-12-23,
  `metrics/line_effectiveness.py`): home page gains two cards, "Most
  effective line"/"Least effective line" of the season, ranked by
  5-on-5 shot-attempt share relative to the team's own 5v5 baseline
  over the same qualifying games -- never by goals (goals shown for
  context only). Every forward trio that shared any 5v5 ice time at
  all is a candidate (a wider pool than the Lines card's clustered
  L1-L4), gated by a shared-minutes floor below which a trio is never
  enumerated; shrunk toward the team baseline via the existing
  `shrink_rate` tool with a prior strength in shared minutes, tiered by
  the existing confidence-tier vocabulary (its own exposure unit,
  shared trio minutes, never a per-player pool); style-labelled
  (`drives_offense`/`suppresses_chances`/`two_way`/`getting_outshot`/
  `balanced`) purely from how its shrunk rates compare to baseline.
  Coverage is the games with BOTH shift data AND shot-event data on
  file (a real subset of the Lines card's own shift-only cut), always
  stated on the card. Fewer than two trios clearing the floor renders
  an honest "not enough shared ice time yet to rank lines this way"
  state, never a forced ranking. **NHL only at the time this was
  built** -- PWHL had **zero** shot-event data on disk at the time
  (building it was explicitly out of scope for this task). **PWHL shot
  events were built in a later task (2026-12-23, see the entry below)
  and `capabilities.line_effectiveness` is now `true` for PWHL too.**
  Floors/prior-strength/style-threshold constants live in `config/
  leagues.json`'s per-league `line_effectiveness` block, marked
  PROPOSED (NHL: `min_shared_toi_minutes` 20,
  `established_shared_toi_minutes` 60, `shrinkage_k_minutes` 30,
  `style_threshold_attempts_per_60` 4.0; PWHL gets a proportionally
  smaller block, no longer dormant -- see the entry below). No
  adjustment for opponent strength, zone starts, or deployment context
  -- stated on the card's own `(i)` info icon, not just in this doc.
  `CURRENT_SCHEMA_VERSION` bumped 15 -> 16 (`team_summary.schema.json`
  gains the new `line_effectiveness` field; `deployment`/`lines` each
  gain `latest_game_date` and a `since_date` per scope, for the last-N
  fix above), with a pure-bookkeeping migration bridge
  (`migrate_any_role_baseline_v15_to_v16`) since career baselines carry
  none of these fields. Real data regenerated end-to-end (career
  baselines bridged in place, player-metrics and team-summary
  recomputed against already-on-disk games/shifts/shots/peers, zero
  live calls) -- the real NHL numbers as of this writing: most
  effective line DeBrincat-Finnie-Brandsegg-Nygård (two_way, ~107
  shared 5v5 minutes across 13 games, established tier, 55% shrunk
  attempt share despite a 1-4 goal deficit -- a clean example of the
  feature doing its job, since a goals-only view would have called this
  trio bad); least effective Compher-Kolesar-Dach (getting_outshot,
  ~29 shared minutes across 3 games, early_read tier, 38% shrunk
  attempt share despite an even 2-2 goal split). `site/sample-data/`
  and `site/tests/fixtures/` regenerated from real pipeline runs (an
  isolated `io_paths.DATA_DIR` monkeypatch for the fixtures run, never
  touching the real `data/` dir; `all-live`/`wrong-*-schema-version`
  fixtures copied/patched from the real, recomputed data) per the
  established convention, not hand-edited.
- PWHL shot events (Phase 1+2, 2026-12-23, `docs/DATA-SOURCES.md`
  2.13): real per-game shot ingestion for PWHL, via a second live call
  per finished game (`?feed=gc&tab=pxpverbose&game_id=<id>`,
  `sources/pwhl.py`'s `parse_play_by_play_shots`, `ingest.py`'s
  `ingest_pwhl_team_shots`) -- shot/blocked_shot events only, never
  `goal` events (every real goal also appears as a `shot` event;
  turning the `goal` event into a second one would double-count, see
  2.13.2). Orientation-free by design: `x_norm`/`y_norm`/`zone` are
  always `null` for PWHL (`ShotEvent` widened to allow this,
  `GameShotsDocument` gained `scorer_on_ice_goals_checked`/
  `_matched`/`line_attribution_reliable` provenance fields) -- PWHL had
  no per-period attacking-direction derivation at the time this was
  written (2.12.3's finding stood); **this is no longer true -- see the
  orientation-derivation entry below, 2026-12-23.** Validated against
  the real box score every game:
  goals, opponent shots-on-goal (the box score's `shots` field, NOT
  `shots_on` -- a real, surprising quirk confirmed exact across all 3
  games, see 2.13.3), and per-player blocked shots all reconciled with
  zero mismatches across the 3 real finished Clutch games on file
  (370/373/386); a scorer-on-ice alignment check (did the goal scorer
  actually show up on ice, per the already-ingested `gameshifts` data,
  at the goal's real elapsed second -- using an INCLUSIVE shift-end
  bound, required by real clock-rounding between the two feeds, see
  2.13.4) hit 9/9, 5/5, and 2/3 -- the one shortfall isolated to a
  real, diagnosed gap in one player's own shift data, not a parsing
  bug; `ingest.py`'s `SCORER_ON_ICE_RELIABILITY_THRESHOLD = 0.5` keeps
  that one anomaly from excluding its whole game's trio attribution.
  New `config/leagues.json` capability `shot_events` (true, both
  leagues) gates a new orientation-free `shot_summary` field
  (`metrics/shots.py`'s `skater_shot_summary_by_strength`/
  `goalie_shot_summary_by_strength`, by strength state -- attempts/on
  goal/goals/shooting % for a skater, shots faced/goals against/save %
  for a goalie) -- computed for NHL too (bookkeeping only) but only
  RENDERED on the site for a league whose `shot_location` is false
  (PWHL's `ShotSummarySection.astro`, shown instead of
  `ShotZoneSection.astro`). `capabilities.shot_location` corrected from
  an unimplemented placeholder `true` to its honest `false` for PWHL.
  Phase 2 (line effectiveness): `capabilities.line_effectiveness`
  flipped to `true` for PWHL, reusing the NHL code path unchanged --
  `metrics/line_effectiveness.py` gained a `zone_data_available`
  param/`_line_attribution_reliable` exclusion so a PWHL trio's
  `slot_for`/`slot_against` (now nullable in both schema and TS types)
  are `null`, never a false `0`, and the site hides that row entirely
  (`LineEffectivenessCard.astro`'s `showSlotRow`) rather than showing
  an empty dash. With only 3 real games, PWHL's real computed line
  effectiveness still landed one trio in `established` and one in
  `settling` (not forced into `early_read`/below-floor the way the
  original task guessed it might) -- sanity-checked, not re-tuned, the
  dormant PWHL floor block from the prior task. Phase 3 (per-period
  orientation derivation) was explicitly NOT attempted in this task --
  Phases 1+2 were already full-sized with real findings/fixes, not the
  "clean and small" precondition the task set for attempting the
  stretch goal. **It was built in a later task -- see the orientation-
  derivation entry below, 2026-12-23.**
  `CURRENT_SCHEMA_VERSION` bumped 16 -> 17 (pure bookkeeping for
  `career_baseline.schema.json`, `migrate_any_role_baseline_v16_to_v17`);
  real NHL `data/nhl/` and PWHL `data/pwhl/` both recomputed end-to-end
  against already-on-disk games/shifts/shots/peers (career baselines
  bridged in place first via `migrate-career-baselines`) at zero live
  calls beyond the one schedule re-check mentioned above. `site/
  sample-data/` and `site/tests/fixtures/all-live/` regenerated from
  real pipeline runs/real recomputed data (never hand-built from
  scratch; `wrong-schema-version/nhl/players/8481523.json` hand-patched
  with a minimal valid `shot_summary` block, since that fixture is
  deliberately shape-complete-but-wrong-version by design, not meant to
  be regenerated end-to-end).
- Four-task session (2026-12-23): tier scaling, PWHL shot orientation,
  jersey numbers, avatar slot. **Tier scaling:** PWHL's confidence-tier
  "established" boundaries were NHL-sized (tuned for 82 games) --
  `config/leagues.json` gained `games_per_season` (82/30) and every
  SEASON-exposure threshold (`min_sample.skater_toi_seconds` 9000->3300,
  `min_sample.goalie_shots_against` 250->90,
  `line_effectiveness.min_shared_toi_minutes` 5->7,
  `line_effectiveness.established_shared_toi_minutes` 15->22) is scaled
  by that ratio; a new `established_min_shared_attempts` floor (NHL 80,
  PWHL 40, both PROPOSED) stops a trio reaching "established" on quiet,
  low-event ice time alone. Window/last10 thresholds and shrinkage's own
  `k` are explicitly UNCHANGED (statistical units, not season-length
  ones). One Clutch-only `(i)` note (`labels.info.tier_scaling`) on each
  page title explains this once; no per-item "PWHL's season is short"
  text anywhere. See `docs/METRICS.md`'s "Confidence tiers scaled to
  season length" for the full old-vs-new table and real player/trio
  movements. **PWHL shot orientation, finally built**
  (`docs/DATA-SOURCES.md` 2.14): `sources/pwhl.py`'s
  `derive_period_orientations` works out attacking direction per (game,
  period, team) from the shots themselves (goal anchors, the two-teams-
  attack-opposite-ends mutual constraint, a shot-median cross-check) --
  conservative by design, marking a period UNORIENTED (never guessing)
  whenever the evidence disagrees, including the two real contradiction
  cases 2.12.3 originally flagged (both teams' own goals implying the
  same side; a team's own shot median contradicting its own goal).
  Re-derivation runs every pipeline run, so coverage only grows.
  `capabilities.shot_location` is `true` for PWHL again (this time for
  real); `player_metrics.schema.json` gained `shots_placed`/
  `shots_unoriented` on `shot_zones`, shown everywhere as a "placed N of
  M shots" coverage line. Real result across the 3 games on file: 133 of
  230 shots (~58%) placed; PWHL's line-effectiveness trios now get real,
  non-null `slot_for`/`slot_against` wherever their shared ice overlaps
  an oriented period. `CURRENT_SCHEMA_VERSION` bumped 17 -> 18 (shared
  with jersey numbers below), pure-bookkeeping bridge
  `migrate_any_role_baseline_v17_to_v18`. **Jersey numbers:** needed
  ZERO live calls for either league -- `sweater_number` was already
  parsed into every per-game row for both NHL and PWHL. Added a required
  `jersey_number` field to the player document (most recent game's
  value, null if none) and rendered it next to the player's name.
  **Avatar slot:** the player page's long-reserved, empty `.jersey-slot`
  div is now a circular initials badge (`lib/format/playerInitials.ts`)
  in the league's own accent color -- still never a real photo; no
  image-loading path exists, CSP unchanged. Real NHL `data/nhl/` and
  PWHL `data/pwhl/` recomputed end-to-end offline (career baselines
  bridged, PWHL's 3 shots files deleted and regenerated from
  already-cached raw play-by-play, zero live calls beyond this task's
  own explicit budget, which ended up spending 0 of its 4 allowed calls
  since jersey numbers were already on file); `site/sample-data/` and
  `site/tests/fixtures/` regenerated the same way as prior rounds
  (`wrong-schema-version/nhl/players/8481523.json` hand-patched again,
  same established exception).
- Real rink graphic, CSS-only shot filters, linemate position-group fix
  (2026-12-23). **Real rink graphic:** `ShotDotRink.astro` now draws a
  true offensive-zone half-rink (real NHL feet, net at top via a single
  SVG `rotate(-90)` group transform -- `lib/format/rinkGeometry.ts`) --
  blue line, goal line, rounded boards corners, net, crease, trapezoid,
  faceoff circles/dots/hash marks -- replacing the old bare-rectangle
  chart. The SAME component now serves the goalie page too (shots
  faced, goal-against/save only, same coordinate frame, no per-role
  flip needed); `ShotZoneRink.astro`/`shotRinkBounds.ts` retired.
  `config/leagues.json`'s `shot_zones.zones` were retiled into a
  gapless real-feet partition of the offensive zone (new `left_wing`/
  `right_wing` fill a real gap the old map had; `neutral_other` renamed
  `long_range_other`; both leagues now share the identical zone list);
  PWHL's `x_norm`/`y_norm` are converted to real feet (`sources/
  pwhl.py`'s `_units_to_feet`, two new PROPOSED config constants,
  `units_per_foot_y` explicitly weaker-evidence than `units_per_foot_x`
  -- see `docs/DATA-SOURCES.md` 2.15) instead of staying in the feed's
  own raw units. **CSS-only shot filters:** Outcome/Strength radio
  fieldsets + a "Show zone outlines" checkbox above every shot chart,
  `:has()`-driven, zero script (`ShotZoneSection.astro`) -- degrades to
  "every dot shows" on a browser without `:has()` support, by design.
  **Linemate position-group fix (a real bug):** a forward's "top
  linemates" could include a defenseman (confirmed real example: Moritz
  Seider used to rank as Lucas Raymond's #2 most-frequent partner) --
  `metrics/deployment.py`'s new `filter_overlap_to_group` now restricts
  5v5-linemate and PK-partner ranking to the player's own position
  group (PP units deliberately NOT filtered -- mixed units are real);
  display limit dropped top-3 -> top-2 for both groups. `config/
  labels.json`'s `linemates_heading` split into `linemates_heading_
  forward`/`linemates_heading_defense` ("Linemates" / "D partner").
  `CURRENT_SCHEMA_VERSION` bumped 18 -> 19 (`shot_zones.shots[]` gained
  a required `strength_state`; a goalie's `shot_zones` now populates
  `shots[]` too -- pure-bookkeeping bridge `migrate_any_role_baseline_
  v18_to_v19`; the zone retiling/PWHL unit conversion are values-only
  changes bundled into the same bump). Real NHL `data/nhl/` and PWHL
  `data/pwhl/` recomputed end-to-end offline (career baselines bridged;
  PWHL's 3 shots files deleted and regenerated from already-cached raw
  play-by-play to pick up the new feet-based coordinates and retiled
  zones; NHL's existing shots files had only their `zone` field
  recomputed in place, since NHL's `x_norm`/`y_norm` didn't change) --
  zero live calls. `site/sample-data/` and `site/tests/fixtures/`
  regenerated the same way as prior rounds. New `site/tests/shot-
  filters.test.ts` (every dot carries exactly one outcome + one
  strength class; every filter `<input id>` has a matching `<label
  for>`; zero inline `style="..."` anywhere in the built site).
  **Still open:** the goalie-page redesign (zone-shading -> shared dot
  component) was a judgment call made from the brief's literal wording,
  not separately pre-approved -- worth a second look; `units_per_foot_y`
  (~3.5) is real but weaker evidence than `units_per_foot_x` (~2.854)
  and should be revisited once more PWHL games are on file; the
  left/right-point simplification at x∈[25,54]ft (two zones, not
  three) is a deliberate simplification, not exhaustively validated
  against broadcast convention.
- Eight-task UI-cleanup session (2026-12-23): team themes, a CSS-only
  league-switch pill, the home page split into three real sub-pages
  (`/`, `/lines/`, `/trending/` -- NHL; `/clutch/` + the same two under
  it -- PWHL; `pages/*.astro` are now thin per-league route wrappers
  only, the real content lives in `components/pages/LeadersPage`/
  `LinesPage`/`TrendingPage`/`PlayersIndexPage`/`PlayerPage.astro`; no
  analysis on the leaders page still holds), a real line-display-order
  bug fix (Borgiel), a player-page layout rebalance (owner chose to
  keep the new balanced layout even though it runs ~400px taller for a
  data-heavy skater), shot-chart fixes (SOG filter, a missing "shot
  blocked" + caveat icon, a rink-boundary clipPath fix), real player
  bio fields (height/weight/handedness -- NHL via `roster/{team}/
  current` + a capped per-player `landing` fallback, PWHL via a capped
  per-player `profile` fetch; write-once, converges over several
  nightly runs, `CURRENT_SCHEMA_VERSION` 20->21), and new deployment-
  card insights (Task 8, `CURRENT_SCHEMA_VERSION` 21->22): each
  deployment scope gains `special_teams_rank`/`shift_length_vs_group`
  (cheap, computed in `metrics/lines.py` from data already aggregated
  there) and `impact` (`metrics/impact.py`, new -- on-ice-vs-off-ice and
  with/without-his-top-linemate 5v5 shot-attempt-share splits, reusing
  `metrics/line_effectiveness.py`'s GameRecord/TeamBaseline/shrink-
  toward-baseline machinery at n=2 instead of n=3, gated by the same
  `line_effectiveness_supported` flag, no new capability added). A real
  bug was caught and fixed before this shipped: the first draft showed
  a shrunk number next to a "too few games yet" badge for an on-ice/
  with-without sample below its own floor, instead of hiding the number
  entirely the way every other `TIER_INSUFFICIENT` read in this
  codebase already does -- fixed to match that convention (see
  `metrics/impact.py`'s own note on this). Site: a new "Deeper look"
  compact stat grid on every skater's Deployment section
  (`DeploymentScopeBlock.astro`, one `(i)` icon covering both shot-
  share insights, honest per-cell "not enough yet" states, reusing the
  existing confidence-badge component). NHL ≤8/PWHL ≤3 live-call budget
  for the whole 8-task session (bio task only) came in at 7 NHL / 3
  PWHL, both now fully spent; every other task's data work (including
  all of Task 8) was done from already-on-disk games/shifts/shots/
  peers, zero further live calls. `config/leagues.json` gained a small
  per-league `on_ice_impact` block (`min_on_ice_toi_minutes`/
  `established_on_ice_toi_minutes`, PROPOSED, games_per_season-scaled);
  the with/without split deliberately reuses `line_effectiveness`'s own
  constants rather than adding duplicates. `SHIFT_LENGTH_LABEL_
  THRESHOLD_SECONDS` (+-5s, `metrics/lines.py`) is a first guess, not
  validated against real data the way the style/form thresholds are.
  Real NHL/PWHL data recomputed end-to-end offline (career baselines
  bridged, player-metrics/team-summary recomputed from already-on-disk
  data); `site/sample-data/`/`site/tests/fixtures/` regenerated the
  same way as every prior round. Pipeline 769 tests passed/ruff clean,
  site 233 tests passed (up from 225, new `tests/impact-grid-format.
  test.ts` for the new pure formatting helpers) as of this session's
  end; Playwright screenshots (`.qa-screenshots/task8-*`) confirmed the
  new grid at 1440/768/1024/375px with zero reproducible console/CSP
  issues. **Note on this round's own hygiene:** a broad `ruff format`
  pass (meant to clean up only this session's touched files) ended up
  reformatting ~30 files across the pipeline that this session never
  otherwise touched -- all confirmed whitespace/line-wrap only (full
  test suite stayed green throughout), but it's a larger diff than this
  task strictly needed; worth a look before committing if a tighter
  diff is preferred.
- Layout-defects pass (2026-12-23): a dedicated round on real, confirmed
  visual bugs across the site, found by inspecting real built pages at
  1440/1024/768/375px (Playwright, `PLAYWRIGHT_HOST_PLATFORM_OVERRIDE=
  mac14` needed on this mac13 host for the Chromium binary to install
  at all), never guessed. **Real bugs fixed:** (1) `.card` padding was
  flat at every width -- now 16px mobile/24px desktop (one shared rule
  in `global.css`, reused by every card automatically); (2)
  `StatsTable.astro`'s "STAT" header rendered right-aligned against its
  own left-aligned rows -- a genuine Astro scoped-style specificity bug
  (`thead th`'s `data-astro-cid`-inflated specificity beat the
  `.col-stat` override), same category already seen once before in
  `PlayersIndexPage.astro`'s roster table -- fixed there too (`.col-
  form` had the identical latent bug, just not visibly misaligned since
  both header and body lost the same way). (3) A goalie's Deployment
  card used to render alone, full-width, showing only "not applicable
  to this role" -- `PlayerPage.astro` now omits that whole row entirely
  for a goalie. (4) The home Leaders page's Save % card could truncate
  a real name ("Michal Postava" -> "Micha...") once a confidence badge
  crowded the row -- the badge is gone from every home-page leader row
  (player-page only now) and the name wraps instead of ellipsis-
  clipping, `LeaderList.astro`. (5) `PlayersIndexPage.astro`'s roster
  table gained G/A/+/-/TOI-per-game (skaters) and GAA/SA (goalies)
  columns, responsive column collapse at 48rem/64rem, a real empty
  (not dashed) FORM cell plus an explanatory `(i)`. (6)
  `LineEffectivenessCard.astro` redesigned: players now LW-C-RW ordered
  (`lib/format/lineSlots.ts`'s existing `orderForwardLine`, same helper
  `LinesCard.astro` already used) as chips with position pills instead
  of an arbitrary-order sentence, style label as a real chip, stats
  grouped under bold headers ("Ice time"/"Shot attempts"/"Scoring
  chances"/"Goals"). The Lines page's duplicate "Lines"/"Lines" H1+H2
  fixed by renaming `config/labels.json`'s `deployment.team_heading` to
  "Team lines" (one config change, all 3 call sites). (7) Shot-location
  filters are now two native `<select>`s (Outcome/Strength) in a
  compact toolbar instead of a radio-fieldset column with a large dead
  area beneath it -- still zero script, via `:has(select option
  [value]:checked)`; `tests/shot-filters.test.ts` rewritten for the new
  markup. (8) `DeploymentSection.astro` had a stray `margin-top` that
  pushed the Deployment card's top edge 16px below Style's in their
  shared two-col row (bottom edges matched via `align-items: stretch`,
  tops didn't) -- removed; spacing is owned once, by `PlayerPage.astro`'s
  `.section-row` wrapper, never by a card itself.
  **`npm run layout-check`** (new, `site/scripts/layout-check.mjs`,
  dev-only, NOT part of `npm test`): a Playwright-driven script against
  the built `dist/`, checking (a) card vertical overflow, (b) a REAL
  page-level horizontal scroll (deliberately not the naive
  `scrollWidth>clientWidth`, which false-positives on `InfoIcon`'s
  `.info-tip` tooltip box -- a real, invisible-by-default
  `position:absolute` layout box that inflates `scrollWidth`/
  `scrollHeight` with zero visible pixels; confirmed by hand this
  round, and also the reason (a)'s check ignores invisible descendants
  the same way, including a closed native `<details>`, which this
  Chromium build hides via a mechanism that isn't literally
  `display:none`), (c) card header/body left-edge alignment, (d)
  sibling-same-row top-edge alignment (grouped by the container's own
  `grid-template-columns` track count), (e) a truncated name next to a
  visible badge. Confirmed clean (zero findings) across both leagues'
  home sub-pages, players list, one skater, one goalie, at 1440/375px,
  against real recomputed `data/` (24 page/width combinations). Site
  233 tests passed, pipeline 769 tests passed/ruff clean (pipeline
  untouched this round). No live calls, no commits, no AI attribution
  added. **Not addressed, lower priority / judgment calls, not re-
  litigated this round:** the style-chip/confidence-badge color
  palette is reused as-is, not re-themed; `layout-check.mjs`'s
  sibling-row-alignment check assumes `grid-auto-flow: row` with every
  child spanning exactly one track (true for every grid on this site
  today, not asserted generically).
- League-aware pronouns, a real bug fix (2026-12-23): every player-
  facing "he/him/his" on the site was hardcoded regardless of league --
  wrong on PWHL (Detroit Clutch, a women's league) pages. Site-side fix:
  any text needing a pronoun now carries a literal `{he}`/`{him}`/
  `{his}`/`{He}`/`{Him}`/`{His}`/`{HE}`/`{himself}`/`{Himself}` token
  instead of the hardcoded word (a contraction like "he's" is written
  `{he}'s`, needing no token of its own); `site/src/lib/format/
  pronouns.ts`'s `resolvePronouns`/`resolvePronounsDeep` resolve those
  to he/him/his (NHL) or she/her/her (PWHL) once `league` is known.
  `loadLabels(league)` (signature changed, now `League`-aware with a
  `Map<League, LabelsDoc>` cache -- both leagues build in the same
  `astro build` process, so a single cached value would leak one
  league's resolved text onto the other's pages) resolves the whole of
  `config/labels.json` once per league; a handful of literal strings
  outside that file (`format/career.ts`, `format/streaks.ts`,
  `DeploymentScopeBlock.astro`, `PlayersIndexPage.astro`'s FORM-column
  tooltip, and four spots in `PlayerPage.astro` -- the confidence-tier
  notes, the Style section's info icon, and the multi-team-season
  note) needed the same token treatment directly. Pipeline-side fix:
  `metrics/career.py`'s `direction_label` text is computed and written
  directly into a player's own JSON at pipeline time, not resolved at
  site-render time, so the site-side fix can't reach it -- replaced the
  old `CAREER_TOO_FEW_EVENTS_LABEL`/`CAREER_DIRECTION_LABELS` module
  constants with `career_too_few_events_label(league)`/
  `career_direction_labels(league)` functions; `classify_career_
  direction` gained a `league: str = "nhl"` keyword param (defaulted so
  the ~15 existing unrelated test call sites didn't all need touching),
  threaded through `player_metrics.py`'s `_build_stat_entry` ->
  `_skater_stat_entry`/`_goalie_stat_entry` -> `build_player_document`'s
  two call sites. Confirmed this pipeline path is currently dormant for
  the PWHL (`capabilities.career` is still false there, see the PWHL
  entry above) -- fixed proactively since PWHL career support is
  already a flagged, not-yet-built Open item, not in response to a
  currently-visible symptom. Verified for real, not assumed: built
  both leagues (`npm run build`, real on-disk `data/`, no sample-data
  override) and grepped every single `dist/clutch/**/index.html` for
  bare he/him/his/He/Him/His/HE/himself/Himself -- zero hits, and zero
  unresolved `{...}` tokens anywhere in `dist/`; spot-checked the NHL
  side still renders "his" unchanged. New tests: `site/tests/
  career-status.test.ts` and `streaks-format.test.ts` each gained PWHL
  assertions; `pipeline/tests/test_career.py` gained a `TestCareerPro
  nouns` class plus one `league="pwhl"` case on `classify_career_
  direction` itself. Site 237 tests passed (up from 233), pipeline 774
  passed/ruff clean (up from 769). `config/labels.json`'s own
  `$comment` documents the token convention for future edits; the same
  edit was hand-copied to its four mirrors (`data/labels.json`,
  `site/sample-data/labels.json`, both `site/tests/fixtures/*/
  labels.json`) per the established convention -- nothing auto-syncs
  them. No live calls, no commits, no AI attribution added.
- One-script refresh + scheduling (2026-12-25): `scripts/refresh.sh`
  (bash, macOS/Linux, `set -euo pipefail`, hand-reviewed for shellcheck-
  cleanliness since shellcheck itself wasn't installed in this
  environment -- every expansion quoted, no GNU-only flags, no bash-4-only
  syntax since stock macOS ships bash 3.2 as `/bin/bash`) is the one script
  that updates everything: refuses root, resolves its own repo root,
  augments `PATH` for a scheduler's minimal environment (Homebrew both
  architectures, `~/.local/bin`, `~/.cargo/bin`, nvm's default alias) and
  fails closed (exit 4) if `uv`/`node`/`npm` still can't be found, takes an
  mkdir-based single-instance lock with stale-pid detection, validates the
  new `config/refresh.json` (per-league live-call caps, min-hours-between-
  refreshes, log retention) against a new `config/refresh.schema.json` via
  a new `pipeline/wingdex_pipeline/refresh_config.py` (fails closed, exit
  5, on an invalid config), runs `wingdex-pipeline run --max-calls <cap>`
  per league (one league failing never blocks the other; overall exit
  non-zero if either did), then builds the site to `site/dist.staging/`,
  smoke-checks it (key pages present/non-empty, CSP meta tag present, no
  inline `style=`/`<script>`), and atomically swaps it into `site/dist/`
  (keeping exactly one `site/dist.prev/`) only on success -- a build/
  smoke-check failure leaves the live `site/dist/` completely untouched.
  Writes `data/last-refresh.json` (gitignored -- start/end/outcome, per-
  league calls-used-vs-cap/games-ingested/games-unavailable/fail_step,
  build/swap outcome) and rotates `logs/refresh-YYYYMMDD.log`; on a non-ok
  outcome writes `logs/LAST-FAILURE.txt` (removed on the next ok run) and
  fires a local `osascript` notification on macOS -- no network, no
  secrets, no email/webhook/Slack integration. Flags: `--league nhl|pwhl`,
  `--force`, `--catch-up`, `--dry-run` (zero live calls, zero build, just
  prints the plan), `--no-build`, `--rollback` (swaps `dist`/`dist.prev`
  back, exit 7 if there's no previous build), `--help`. **A real, confirmed
  finding while building this:** `astro build --outDir <dir>` moves files
  with an internal filesystem rename, which fails with `EXDEV` when
  `<dir>` is on a different filesystem/volume than the site directory
  (e.g. plain `/tmp` on macOS) -- `refresh.sh` always stages at
  `site/dist.staging/` (a sibling of `dist/`, guaranteed same filesystem)
  specifically to avoid this, rather than needing a "build in place and
  copy" fallback. Two small, additive pipeline-side changes made this
  possible without reimplementing any of `cli.py`'s existing `run`/
  `run_pwhl` logic: `http.py`'s `RateLimitedSession` gained a read-only
  `call_count` property, and `run`/`run_pwhl` gained an optional
  `--json-summary <path>` flag that writes one machine-readable JSON
  summary (calls used, games ingested, games still unavailable) at the end
  of a successful run only -- both fully covered by existing-style pytest
  tests, zero change to either function's default (flagless) behavior.
  Per-league call caps (`config/refresh.json`'s `_comment_calls` fields,
  also derived in full in `docs/OPERATIONS.md`): NHL `normal_max_calls`
  60 / `catchup_max_calls` 150 (fixed overhead ~28: schedule 1 + league
  peer refresh 19 + bio up to 8, plus 3 calls/new game); PWHL 20/40 (fixed
  overhead ~8: season+team+schedule 3 + peer refresh 2 + bio up to 3, plus
  3 calls/new game) -- both far under `http.py`'s own 300-call hard
  ceiling, which stays in force as the final backstop regardless. Also
  added: `scripts/launchd/com.wingdex.refresh.plist.template` (04:30
  local, `RunAtLoad: false`) plus `scripts/install-launchd.sh`/
  `uninstall-launchd.sh` (print exactly what they'll do, refuse root, ask
  y/N, use the modern `launchctl bootstrap`/`bootout` -- neither script
  was run this session, per the task's own instruction not to touch
  `~/Library`/`launchctl`); `docs/OPERATIONS.md` (new) covers all of the
  above plus a ready crontab line and a systemd service+timer example for
  a Linux host, and documents that a future GitHub Actions job (Phase 4)
  is expected to call this same script rather than reimplement it.
  `scripts/tests/test_refresh.sh` (68 assertions, all passing) plus
  `scripts/tests/stubs/{uv,node,npm,osascript}` test every documented
  behavior (lock contention + stale-lock recovery, refuse-root via a
  `WINGDEX_REFRESH_FAKE_UID` mock, a parallel `WINGDEX_REFRESH_FORCE_
  MISSING_TOOL` mock for the tool-missing path, caps read from config and
  passed through for both normal and `--catch-up`, min-interval skip +
  `--force` override, one league failing while the other succeeds (and
  both failing), build failure and smoke-check failure each leaving
  `dist/` untouched, atomic swap keeping exactly one previous build,
  rollback with and without a previous build to roll back to, `--no-build`,
  `--dry-run` making zero live calls, the status file's documented shape,
  log rotation, and the failure-notification file/`osascript` call) --
  the stub `uv` delegates every call through to the REAL `uv` (and thus
  the real `pipeline/` venv) except the one `wingdex-pipeline run
  --source live` call itself, so config validation/status-JSON-building
  are exercised for real, not reimplemented in a stub. Pipeline test
  count: 796 passed (up from 774)/ruff clean. No live calls, no commits,
  no AI attribution added.
- Two parallel tasks, 2026-12-30: a team-record data layer (pipeline-only,
  partially complete), and a new `docs/HOSTING-OPTIONS.md` (discovery-only,
  complete). Coordinator verified both against the real, merged repo
  afterward (build + serve + curl, pytest + ruff) rather than taking either
  on faith -- see `docs/HOSTING-OPTIONS.md`'s own "Verified against the
  current routes" section for that check's results.
  **Team-record data layer: Task 1 of 3 done, Tasks 2-3 explicitly not
  attempted this round.** New `data/schema/team_record.schema.json` +
  `metrics/team_record.py` compute NHL standings (full, all fields, via
  `standings/now` + `team/summary`) and vitals (GF/GP, GA/GP, PP%, PK%,
  shots-for/against per game, faceoff%, computed shooting%/save%) and PWHL
  standings (derived from `?feed=modulekit&view=scorebar` -- confirmed no
  dedicated PWHL standings endpoint exists, three dead-end probes logged in
  `docs/DATA-SOURCES.md` 2.17); PWHL has **no** team-vitals equivalent
  (`capabilities.team_vitals: false` for PWHL, `true` for NHL -- an honest
  gap, not a partial grid). New finding that corrects a standing
  assumption: PWHL now has real Eastern/Western conferences (`docs/
  DATA-SOURCES.md` 2.17), not the single flat 12-team league this doc
  previously assumed. Real reconciled data as of this writing: DET (NHL)
  15-20-5 (35 pts, rank 28/32), Clutch (PWHL) 3-0-2 OTL (8 pts, rank 7/12)
  -- both cross-checked two independent ways, zero mismatches. **The
  PWHL figure above was WRONG -- see the points-rule bug fix entry
  below (2026-12-30): the PWHL's real points system is 3-2-1-0, not
  the NHL's 2-1-0, so the Clutch's real total is 11 points, not 8.**
  `completeness.py` gained `check_team_record_completeness` (league-wide
  team-count check via `rank.league.of`, never the division-scoped
  `standings_table` row count; Detroit's own games-played reconciled
  against on-disk game files). `cli.py`'s `run`/`run_pwhl` now also fetch
  team-record data every run (**+2 NHL / +1 PWHL calls going forward --
  `docs/OPERATIONS.md`'s call-budget table is now stale and needs updating
  before the next real scheduled run**, not done this round per explicit
  task scope). Pipeline: 820 passed (up from 796)/ruff clean, both
  independently re-confirmed by the coordinator, not just reported.
  **Not built this round, deliberately, to avoid shipping either half-done:**
  Task 2 (a faceoffs stat/card -- NHL boxscore has no raw win/attempt
  counts, only `faceoffWinningPctg`, but play-by-play `faceoff` events
  already carry `winningPlayerId`/`losingPlayerId` for free going forward,
  for games ingested from here on; PWHL's `gamesummary` already computes
  real `faceoff_wins`/`faceoff_attempts` internally and currently discards
  them -- zero new calls needed to retain them, including backfilling the
  3 already-ingested real PWHL games from cached raw bytes) and Task 3 (the
  site-side team-home-page routes and nav restructuring this data layer was
  built for -- `/` and `/clutch/` are still the player-leaders pages, no
  `/leaders/` route exists yet, confirmed directly: same 59 built pages,
  same ten route files, as before this round). **Owner decisions flagged,
  not yet made:** `config/leagues.json`'s new `team_vitals_stats` array
  (9 NHL stat defs) is unreviewed; ~~PWHL's OTL-attribution in
  `parse_pwhl_standings` (marking the N most-recent losses as OT losses
  from a cumulative total, since the feed never says which specific game)
  is a judgment call, flagged in code and docs, not a verified fact.~~
  **Fixed, see the points-rule bug fix entry below (2026-12-30) --
  `parse_pwhl_standings` no longer infers anything; it reads each
  game's own real finish type.**
- `docs/HOSTING-OPTIONS.md` (new, 2026-12-30): a restricted-access hosting
  design for the site (the owner wants it shareable with a short invite
  list, not publicly launched -- GitHub Pages stays a later, separate
  phase). Recommends LAN-only (Caddy bound to the Mac's LAN IP, $0) as the
  baseline plus Tailscale (free Personal plan, <=6 users, unlimited
  devices, no domain needed) for the invited-people case; Cloudflare
  Tunnel + Access is the documented fallback if invitees won't install an
  app and a domain gets bought (confirmed from Cloudflare's own docs:
  Access can't protect a bare `*.pages.dev` without an onboarded domain).
  Confirmed nothing in the site breaks behind plain HTTP, a tunnel, or a
  same-origin reverse proxy -- the CSP and every link/asset path are
  scheme- and host-agnostic; a path-*prefix* deploy (not tested as part of
  the recommended designs, which all serve from a hostname's root) needs
  `WINGDEX_BASE_PATH` set at build time, confirmed by diffing a default
  build against one built with it set. One real, confirmed gap: the site
  has no custom `404.html`, and a non-slash URL (e.g. `/players`)
  302/301s to the slash form under every server checked -- whatever real
  server gets chosen needs to preserve that behavior (Caddy/nginx do by
  default). **Name-exposure findings:** the owner's name/email appear
  nowhere in any tracked file's contents (confirmed by a full-tree grep)
  -- the only places they appear are git commit author metadata (one
  email across all 17 commits, two different author display names) and
  `.git/config`'s remote URL (his GitHub username, local-only, never
  pushed). `http.py`'s `USER_AGENT` already uses a placeholder, non-real
  GitHub URL -- no change needed there. Confirmed from GitHub's own ToS
  that a second free personal account (one option the owner asked about)
  is against GitHub's one-account-per-person policy; a free org with a
  neutral name is the clean way to keep his username out of a future
  public Pages URL instead (Pages project-site URLs are literally
  `<owner>.github.io/<repo>`). Per-league call-budget caps in
  `config/refresh.json` (NHL 60/150, PWHL 20/40) were cross-checked
  against `docs/DATA-SOURCES.md`'s own observed per-endpoint counts and
  still look sensible -- **not yet re-checked against this same session's
  new team-record calls (+2 NHL/+1 PWHL per run, see the entry above)**,
  since that landed in a parallel task after this doc was written. No live
  sports-API calls made researching this doc; all vendor claims cited with
  URL + date, anything unconfirmed marked UNVERIFIED in-doc. Full
  comparison table, numbered setup/verification plan, security checklist,
  and open questions for the owner (Mac vs. Pi, always-on?, router model,
  hostname preference, who/how many need access, domain tolerance, app-
  install tolerance) are in the doc itself, not duplicated here.
- Team home page (team-home-page task, 2026-12-30): "/" and "/clutch/"
  are now a real TEAM page (`components/pages/TeamHomePage.astro`) --
  header strip (record/points/points%/division-or-conference rank/
  league rank/streak/last 10/a "data as of" stamp), a standings table
  (NHL: the Red Wings' own division, real `<table>`/`<caption>`/
  `scope="col|row"` markup, Detroit highlighted via a `.tracked-row`
  CSS class **and** its own bold name text, never color alone, plus a
  plain-text wild-card note when `rank.wildcard` is present; PWHL: the
  Clutch's own conference, filtered client-side from the full 12-team
  `standings_table` the pipeline already returns -- a display filter
  over already-computed rows, same category as `PlayersIndexPage`
  filtering its roster by position group, not new stat logic -- with a
  zero-JS `<details>` disclosure to the full league table), a team-
  vitals grid (each vital's rank -> a top/middle/bottom-third tier via
  the new `lib/format/rankTier.ts`, shown as text **and** a reused
  percentile-bar-style fill, never color alone; an honest
  `NotAvailableCard` for PWHL, whose `capabilities.team_vitals` is
  still `false`), three best/worst vitals as plain descriptive
  sentences (no "should"/causal language), recent-results/upcoming-
  games lists, and a compact team-leaders strip (top entry of each of
  `team_summary.json`'s existing points/goals/assists/save_pct leader
  lists, plus one documented exception: a +/- leader, computed as a
  plain `Math.max` pick over already-loaded player docs' own
  `season_totals_with_team.plus_minus` -- same "pick the biggest
  already-computed number" category as `lib/format/lastUpdated.ts`'s
  `latestGeneratedAt`, chosen over adding a new `team_summary.schema.
  json` field for one stat). The former home page (player leaderboards
  + active point streaks) moved to its own `/leaders/` and
  `/clutch/leaders/` routes, unchanged content; Lines/Trending/Players
  are unchanged routes. `components/HomeSubNav.astro` grew a 5th
  ("Team") and 6th-in-practice ("Players") tab -- every one of Team/
  Leaders/Lines/Trending/Players now shows the same 5-tab strip
  (`lib/paths.ts`'s `HomeSubpage` type: `"team" | "leaders" | "lines" |
  "trending" | "players"`); `Header.astro`'s league switch preserves
  all five across a league switch. New
  `data/schema/labels.schema.json` block `team_home` (+
  `info.team_vitals`/`info.standings`) for this page's own copy,
  republished to the usual four mirrors by hand this round (see below
  -- `publish_labels()` normally does this, but couldn't be run live
  this session). One real pipeline fix, not just a site change:
  `rank.conference` was an optional schema field built for NHL and
  never populated for PWHL -- the league really does have two
  conferences now (`docs/DATA-SOURCES.md` 2.17), so
  `sources/pwhl.py`'s `parse_pwhl_standings` now ranks each PWHL team
  within its own conference too (same points/reg-wins/goal-diff/team-
  code tiebreak as the league-wide rank), no schema change needed.
  Pipeline: 821 passed (up from 820)/ruff clean. New site tests:
  `rank-tier.test.ts` (pure function), `team-home.test.ts` (both
  leagues render, sub-nav tabs, standings accessibility/highlighting,
  vitals never color-only, no inline style/script), and a new build-
  time `internal-link-check.test.ts` (every same-origin `<a href>`
  anywhere in the built site resolves to a real page in `dist/`) --
  plus route/content updates to `routes.test.ts`, `league-switch.
  test.ts`, `card-grid.test.ts`, `leader-row-format.test.ts`, and
  `streaks-display.test.ts`, each of which had hardcoded the bare
  route as the Leaders page (one of those, the form-highlight-row
  check in `leader-row-format.test.ts`, had been silently skipping via
  its own empty-match guard since the 2026-12-23 home-page split moved
  that content to `/trending/` and nobody had re-pointed it -- fixed
  here, not new breakage from this task). **Still open, pending owner
  approval of the pipeline run this task's own harness declined to run
  automatically (classified as a destructive/unwanted action -- see
  this session's own handback for the exact commands):** `uv run
  wingdex-pipeline run --source fixtures` for both leagues (needed to
  regenerate `site/sample-data/` and `pipeline/tests/fixtures/*` with
  real `team_record.json` output, so a build against the committed
  sample dataset -- and `site/tests/fixtures/all-live/` -- succeeds
  again; right now it fails closed on a missing file, by design, same
  as any other missing contract file) and populating the real,
  gitignored `data/nhl/det/team_record.json` / `data/pwhl/det/
  team_record.json` (the cached raw bytes from the prior team-data
  task's live probe -- `.cache/nhl-standings-now.json`/`nhl-team-
  summary.json`/`pwhl-scorebar.json` -- are sitting there ready to
  replay offline at zero further live calls, same established pattern
  as every prior "recompute from already-cached raw bytes" round, just
  not run this session). Until one of those runs, `npm run build`
  against either the sample dataset or the real `data/` dir fails
  closed on the new page's missing `team_record.json`; this is the one
  piece of Task 3 ("a production build on the REAL data") not
  completed this round. `label.json`'s four mirrors (`data/labels.
  json`, `site/sample-data/labels.json`, `site/tests/fixtures/{all-
  live,invalid-player}/labels.json`) WERE already hand-synced this
  round (a pure, validated `json.dump` republish via a one-off script,
  not hand-edited) since that part needed no pipeline run. The dev-only
  `npm run layout-check` script was not run against the new page this
  round for the same reason (no successful build to check yet) --
  worth doing once the above is unblocked.
- **PWHL points-rule bug fix (2026-12-30): a real bug, not a style
  choice.** The PWHL does NOT use the NHL's 2-1-0 points -- its own
  published rulebook text (fetched live via a web-fetch, not a sports-
  API call) specifies **3-2-1-0**: a regulation win earns 3 points, an
  overtime-or-shootout win earns 2, an overtime-or-shootout loss earns
  1, a regulation loss earns 0. `parse_pwhl_standings`/
  `build_pwhl_recent_results` (`sources/pwhl.py`) are fully rewritten:
  every team's record is now rebuilt from its own individual finished
  games (`pwhl_game_finish_type` classifies each one from the scorebar
  feed's own `GameStatusStringLong` field -- `"Final"` regulation,
  `"Final SO"` shootout, `"Final <N> OT"` overtime), not from the old
  cumulative-snapshot fields plus a "mark the N most recent losses as
  OTL" inference, which is gone entirely. A game whose finish type
  can't be determined is **excluded**, never guessed -- new top-level
  `excluded_games` field, with `completeness.py`'s
  `check_team_record_completeness` widened to warn about (not fail on)
  exactly that many missing game files. League/conference rank uses
  the PWHL's real tiebreak order (points, points %, regulation wins,
  then regulation-plus-overtime wins with shootout wins excluded) via
  new competition-ranking logic (`_assign_ranks_with_ties`) -- a
  genuine tie (confirmed real in the fixture data: SEA/MIN) now shares
  a rank value and carries a `tie_note`, never arbitrarily broken. New
  `as_of_date` parameter reproduces a historical standings snapshot
  (used to test the Clutch's real 12/19 state: 2 RW/0 OTW/1 OTL/0 RL,
  7 points in 3 games, .778 points % -- matches the league's own
  weekly notebook for that date). **Corrected real figure:** the
  Clutch's actual record is **3 RW-0 OTW-2 OTL-0 RL, 11 points**
  (rank 4 of 12 league, 3 of 6 Western Conference) -- not the "8
  points, rank 7/12" reported by the now-fixed bug above.
  `data/schema/team_record.schema.json` gained `excluded_games`
  (top-level, required), `ot_wins` (`team_standings_row`, optional,
  PWHL only), `tie_note` (`rank_of`, optional, PWHL only) --
  deliberately never added to any NHL-touching `required` list, so
  `sources/nhl.py` needed zero changes and NHL's own 2-1-0 points stay
  completely untouched. `CURRENT_SCHEMA_VERSION`/`SUPPORTED_SCHEMA_
  VERSION` bumped 22 -> 23 (pure bookkeeping, `migrations.py` gained
  `migrate_any_role_baseline_v22_to_v23`) -- real on-disk career
  baselines were bridged in place and player-metrics/team-summary
  recomputed directly against already-on-disk games/peers/shifts/shots
  for both leagues (zero live calls, a hard `max_calls_per_run=0`
  safety net on the source objects used for the recompute, in case
  that assumption was wrong) to pick up the new stamp; every PWHL
  skater/goalie page and the Clutch's own team_summary.json are now at
  schema_version 23 for real, not just team_record.json. Site: PWHL
  records everywhere (hero stat, standings table, both leagues'
  compact + full disclosure tables) now show the league's own
  four-number RW-OTW-OTL-RL format via a league-conditional branch in
  `TeamHomePage.astro` (`formatRecord`'s `forLeague` param, an
  `isPwhl` flag gating two parallel `<table>` blocks) with a visible
  `(i)` legend (`config/labels.json`'s new `info.pwhl_record_format`);
  NHL's three-number W-L-OTL format and its own table markup are
  byte-for-byte unchanged (verified directly in the built HTML, not
  just by code review). A real tie renders as visible "(tied)" text
  next to the team name (plus the full explanation in a `title`
  attribute) -- never color alone. `types/teamRecord.ts` gained
  `ot_wins`/`tie_note`/`ExcludedGame`; a pre-existing, unrelated gap
  (`InfoText` missing `tier_scaling`, a field that's been real and
  required since an earlier task) was fixed in passing. Real
  `data/nhl/det/team_record.json` and `data/pwhl/det/team_record.json`
  populated for the first time, from already-cached raw bytes
  (`.cache/nhl-standings-now.json`/`nhl-team-summary.json`/`det-
  schedule-season.json`/`pwhl-scorebar.json`), zero live calls.
  **One honest, confirmed gap, not hidden:** `check_team_record_
  completeness` fails when run against this populated real data --
  the standings snapshot (cached 2026-12-30) reports 40 NHL / 5 PWHL
  games played, but `data/{nhl,pwhl}/det/games/` only has 37 / 4 game
  files on disk (last refreshed 2026-12-25), a real cross-cache timing
  gap between this task's standings-only probe and the last full live
  ingest, not a bug in the completeness check itself or in this task's
  logic -- it will self-resolve on the next real `--source live` run,
  which fetches both from the same moment. `pipeline/tests/fixtures/
  pwhl/scorebar.json` was RE-CUT (the previous trim, from the prior
  team-data task, had dropped the one field --
  `GameStatusStringLong` -- this whole fix depends on) from the same
  underlying live capture, 55 real rows (37 finished + Detroit's 18
  scheduled), zero new live calls; `pipeline/tests/test_team_record.py`
  gained tests for every result type (regulation/overtime/shootout
  win and loss), the tiebreak order, the as-of-date snapshot, an
  undeterminable-finish-type exclusion, last-10/streak, and the
  completeness check's new excluded-games handling (both the warn-and-
  pass and the still-fails-when-genuinely-short paths). `docs/DATA-
  SOURCES.md`, `docs/METRICS.md`, and `README.md`'s stale "PWHL
  ingestion doesn't exist yet" line were all updated; this entry's own
  "8 points"/OTL-heuristic mentions above are struck through and
  cross-referenced here rather than rewritten, per this file's own
  running-log convention. Pipeline: 831 passed (up from 821)/ruff
  clean. Site: 260 passed (up from 237 -- new `rank-tier.test.ts`,
  `team-home.test.ts`, `internal-link-check.test.ts` now actually
  EXECUTE against a real build for the first time, having been written
  but blocked by the missing-`team_record.json` gap in the prior
  task), 61 pages built (up from 59 -- the `/leaders/`+`/clutch/
  leaders/` routes from the prior task), `npm run layout-check` clean
  (24 page/width combinations), external-refs check clean. One test
  bug fixed in passing, not a regression this task caused: `team-
  home.test.ts`'s own `<table>` regex never matched a real build
  (Astro injects a `data-astro-cid-*` attribute onto every element in
  a styled component, including `<table>` itself) -- this test had
  never actually run against a real build before (same missing-
  `team_record.json` blocker), so the bug was latent, not newly
  introduced. No live calls beyond what's described above, no commits,
  no AI attribution added.
- Game-gated refresh, team-record reconciliation, call-budget
  re-derivation, User-Agent contact (2026-12-30). **Zero live calls this
  task** -- everything below is offline (stub-based or on-disk fixture
  tests, `--dry-run`, real-config loads). **Game-gated refresh:** each
  league's `wingdex-pipeline run` now gates itself right after its own
  schedule fetch -- "something new" for NHL is a newly-finished game OR
  an awaiting-shift-data game eligible for retry; for PWHL it's just a
  newly-finished game (confirmed by reading `enrich_pwhl_games_with_
  shifts`: PWHL resolves a game's shift status, successfully or
  permanently given up, in the SAME run it ingests that game, so there's
  no multi-run limbo to retry the way NHL has). Nothing new -> a light
  pass (team-record/standings refresh off the already-fetched schedule
  only; peer refresh/bio/career checks skipped entirely, not just
  no-ops) instead of the full pass. `ingest.py` gained
  `games_awaiting_shift_data` (pure disk+schedule scan, zero live calls,
  oldest-first) and `ingest_team_shifts` gained bounded
  `max_games_per_run`/`max_age_days` params (both default `None` ->
  unbounded, preserving every existing caller's behavior) so the NHL
  shift-chart lag (~3-4 weeks, `docs/DATA-SOURCES.md` 1.10.2; the legacy
  HTML fallback stays confirmed dead) doesn't mean retrying every
  awaiting game forever -- a game past `max_age_days` is given up on and
  logged, never silently dropped. New `config/refresh.json` NHL-only
  `shift_retry` block (`max_games_per_run: 5`, `max_age_days: 45`, both
  PROPOSED) and top-level `scheduled_times` (default `["04:30"]`,
  validated by `config/refresh.schema.json`) -- `scheduled_times` is
  consumed only by `scripts/install-launchd.sh` (built a multi-entry
  `StartCalendarInterval` plist block, one `<dict>` per time, an
  `<array>` once there's more than one; `com.wingdex.refresh.plist.
  template` gained a `__START_CALENDAR_INTERVAL_XML__` marker filled via
  sed's `r`/`d` idiom since it's multi-line XML, not a scalar) -- the
  "an extra slot is harmless" property comes entirely from the gate
  logic above, not from any schedule-awareness in `refresh.sh` itself,
  which needed no changes for this part. **Team-record reconciliation:**
  `check_team_record_completeness` compares a standings snapshot against
  already-ingested games, which can transiently disagree if a game
  finishes between the two fetches in the same run -- `cli.py`'s new
  `_reconcile_team_record` helper runs the check, retries the ingest
  once on a mismatch, and reports `"ok"`/`"retried_ok"`/
  `"persisted_mismatch"` (never raises `CompletenessError` to the
  caller, never weakens the check itself) -- a persisted mismatch still
  publishes (every document is individually valid) but `refresh.sh`
  marks that league `"partial"`, reusing the existing severity bucket
  rather than inventing a new one. **Call budgets re-derived**
  (previously undocumented team-record calls: +2 NHL/+1 PWHL per run,
  plus new NHL shift-retry headroom): `config/refresh.json`'s NHL
  `normal_max_calls` 60->70/`catchup_max_calls` 150->165, PWHL
  20->22/40->42 -- both still far under `http.py`'s absolute
  `DEFAULT_MAX_CALLS_PER_RUN=300` backstop. Full per-field derivation in
  `docs/OPERATIONS.md`'s "Call budget derivation" (rewritten) and each
  league block's own `_comment_calls`. **User-Agent contact:** the
  placeholder contact URL baked into `http.py`'s `USER_AGENT` (a
  non-resolving GitHub URL) moved to a new, hand-maintained
  `config/contact.json` (`placeholder_contact_url`/
  `user_agent_contact_url`, validated by `config/contact.schema.json`,
  loaded by a new `pipeline/wingdex_pipeline/contact_config.py` --
  mirrors `refresh_config.py`'s style, exposes `load_contact_config`/
  `contact_url`/`is_placeholder_contact`/a `--check` CLI mode).
  Placeholder detection is self-referential (`user_agent_contact_url ==
  placeholder_contact_url`, both fields in the same file), not a second
  hardcoded literal duplicated across Python and bash; the new
  placeholder value is `https://example.invalid/wingdex-contact` (RFC
  2606 reserved `.invalid`, structurally guaranteed never to resolve,
  vs. the old URL which merely happened not to). `http.py` builds
  `USER_AGENT` via `_build_user_agent()` once at import time (falls back
  to a hardcoded constant if the config itself is unreadable, so
  `http.py` can't fail to import over this) and every
  `RateLimitedSession` construction calls `_warn_if_placeholder_
  contact()` once (stderr, non-blocking) -- a second, independent
  warning layer from `refresh.sh`'s own check, so even a by-hand `uv run
  wingdex-pipeline run --source live` that bypasses `refresh.sh` still
  gets warned. `scripts/refresh.sh` warns loudly (never blocks) on every
  real (non-`--dry-run`) run via the same `--check` CLI.
  `scripts/install-launchd.sh` is the one place that actually REFUSES
  (exits 1 before the y/N prompt, before touching `~/Library`) --
  **confirmed as of this writing: the real committed
  `config/contact.json` is still the placeholder, so installing is
  currently blocked until the owner supplies a real URL** (a project
  page, an issue tracker, a contact form -- no personal name or email).
  Pipeline: 874 passed (up from 831)/ruff clean -- new
  `tests/test_contact_config.py` (14 tests), new `TestGameGatedRefresh`/
  `TestShiftRetryFlags`/`TestTeamRecordReconciliation` classes in
  `test_cli.py`, new `TestGamesAwaitingShiftData`/
  `TestIngestTeamShiftsBoundedRetry` classes in `test_ingest_shifts.py`,
  new `TestScheduledTimesAndShiftRetry` class in
  `test_refresh_config.py`, new `TestUserAgentContact` class in
  `test_http.py`. `scripts/tests/test_refresh.sh`: 86 passed (up from
  68 -- shift-retry-flags-passed-for-nhl-only, persisted/retried
  reconciliation outcomes, the `gate` status-file field, the
  placeholder-contact warning on a real run but not `--dry-run`). New
  `scripts/tests/test_install_launchd.sh` (14 passed) -- deliberately
  narrow: confirms the real refusal fires (safe to run for real, since
  it exits before the y/N prompt or any `~/Library`/`launchctl` touch)
  and unit-tests `build_start_calendar_interval_xml`'s XML generation
  (single time -> `<dict>`, multiple -> `<array>`, and a real bash
  gotcha avoided: `08`/`09` as literal `Hour`/`Minute` values would be an
  arithmetic syntax error without the `10#` base-10 force, since they're
  invalid octal digits) by extracting the live function via `awk` rather
  than a hand-copied duplicate. Both bash scripts hand-reviewed for
  bash-3.2 compatibility again (no shellcheck installed): the empty-
  array splice in `refresh.sh` uses the confirmed-safe
  `"${ARR[@]+"${ARR[@]}"}"` idiom under `set -u`; `install-launchd.sh`'s
  `local -a times=($1)` and `$((10#...))` arithmetic were both directly
  tested on this machine's real `/bin/bash` (3.2.57). Site: untouched,
  260 passed (confirmed unaffected, not just assumed). `docs/
  OPERATIONS.md` gained "Game-gated refresh," "Team-record
  reconciliation," and "User-Agent contact" sections, plus updated exit-
  code/status-file/call-budget/scheduling text throughout; no README
  statement needed fixing. No live calls, no commits, no AI attribution
  added. **Owner must supply, before installing the scheduled job:** a
  real, resolving contact URL in `config/contact.json`'s
  `user_agent_contact_url` (no personal name or email).
- PWHL unknown-TOI appearance fix, durable call accounting, NHL
  shift-retry HTML removal, gate staleness floor (2026-12-30). **Zero
  live calls this task** -- investigation and fixes both worked
  entirely from already-cached raw bytes and already-on-disk `data/`.
  **Investigation (a real, confirmed upstream feed gap, not a parsing
  bug):** PWHL skater Jessica Adolfsson (player_id 215) appears in
  game 398's `gamesummary`/box-score lineup with a full zero-stat row
  (`toi_seconds: null`, `shifts: null`) but has NO row at all among
  that game's 809 `gameshifts` entries (confirmed by direct scan) --
  the league's own peer table (`skater_peers_path`) independently
  reflects the same gap, crediting her `games_played: 3` while her
  summed `toi_seconds` (284) matches only her other two games' real
  ice time (281 + 3), not three games' worth. `completeness.py`'s
  `check_player_games_reconciliation` used to require `toi_seconds >
  0` for a game to count as "played" at all, so this one real
  upstream gap crashed the entire PWHL pipeline run with
  `CompletenessError` before a single player document was written.
  Confirmed (exhaustive scan, both leagues, every skater/goalie
  against its own peer table) she is the ONLY player in this
  situation right now. **Fix, narrowly scoped:** a skater (never a
  goalie -- explicit code-level guard in
  `check_player_games_reconciliation`, not just reliance on data
  shape) whose league-credited game has an explicitly-`null` (not
  `0`, not absent) `toi_seconds` row now counts as an appearance with
  unknown TOI: counted toward games played (matches the league), but
  excluded from TOI-based rates/confidence tier (already handled
  correctly by `metrics/rates.py`'s existing ratio-of-sums math with
  zero code changes needed there) and flagged. New `FlaggedAppearance`
  dataclass + a new `game_entry.toi_unavailable_reason` field (string
  explanation, pronoun-free since it's pipeline-written JSON text, not
  site-resolved via `config/labels.json`'s token convention) record
  every flagged game; `cli.py` prints a WARNING per flagged appearance
  and both leagues' `--json-summary` gain an `appearance_unknown_toi`
  list, surfaced through `refresh.sh`/`build_status_json.py` as a new
  `appearance_unknown_toi_count` status-file field (never silent, never
  failing the run). A genuinely wrong games count still raises
  `CompletenessError` exactly as before -- this exception matches only
  the one specific null-TOI-skater shape, nothing else.
  `CURRENT_SCHEMA_VERSION` bumped 23 -> 24 (pure bookkeeping bridge
  `migrate_any_role_baseline_v23_to_v24`). **Durable call-count
  accounting:** the status file used to report zero/blank calls-used
  for a league that crashed mid-run, because `--json-summary` is only
  ever written at the very end of a successful run -- `http.py`'s
  `RateLimitedSession` gained an optional `call_count_path` that's
  written to disk after EVERY single HTTP attempt (success or
  failure), independent of `--json-summary`; a new
  `--call-count-file`/`call_count_path` plumbed through
  `build_source`/`build_pwhl_source` -> `run`/`run_pwhl` -> CLI
  argparse. `scripts/refresh.sh` now reads `calls_used` EXCLUSIVELY
  from this durable file (every other status field still comes from
  `--json-summary` only on success) -- confirmed via a real mid-run
  crash simulation (a real `RateLimitedSession` + monkeypatched
  `cli_module` internals raising `CompletenessError` after 3 calls:
  the durable file reads "3", `--json-summary` is confirmed never
  written). **NHL shift-retry HTML fallback, fully removed from the
  retry path** (not just confirmed dead, as a prior task had already
  established -- see `docs/DATA-SOURCES.md` 1.10.5): every retry of an
  awaiting-shift game used to waste a second, guaranteed-404 HTML-report
  call before giving up; `ingest_team_shifts` now tries the
  `shiftchart_api` only (1 call per retry instead of 2) -- the
  HTML-parsing code itself (`get_html_shift_report`/
  `parse_html_shift_report`/`build_shift_intervals_from_html`) is left
  in place, unused, a possible future cleanup target, not deleted.
  `config/refresh.json`'s NHL shift-retry headroom comment/
  `docs/OPERATIONS.md`'s call-budget table both updated (up to ~5 calls
  of headroom now, not ~10); `normal_max_calls`/`catchup_max_calls`
  deliberately NOT reduced to match (extra safety margin, not a
  re-tune this task asked for). **Gate staleness floor (both leagues
  are tracked-team-only, a real gap, not a bug):** confirmed by reading
  `ingest_team_games`/`ingest_pwhl_team_games` that BOTH leagues'
  game-gated-refresh light/full decision is scoped entirely to the
  tracked team's OWN schedule (Detroit/Clutch), never league-wide --
  the league-wide peer table (every player's percentile baseline) is
  only ever refreshed during a full pass, so a long enough gap with no
  new tracked-team game (a bye week) would otherwise leave it stale
  indefinitely with nothing in the gate ever noticing. New
  `peers.py.league_peer_table_is_stale(league, season, max_days)`
  reuses the peer file's own `generated_at` timestamp as the "last full
  refresh" signal (elegant: that field is only ever written during a
  full pass already, no new marker file needed); a new
  `--max-days-since-full-refresh` flag on both `run`/`run_pwhl` forces
  a full pass once that timestamp is old enough, even with zero new
  tracked-team games. `config/refresh.json` gained a top-level (shared
  across both leagues, unlike NHL-only `shift_retry`)
  `max_days_since_full_refresh: 2` (PROPOSED, not owner-locked);
  `scripts/refresh.sh` passes it to both leagues' invocations. **Document
  write-order/consistency (investigated, NOT changed this round, by
  design):** `run_pwhl` writes games -> shots -> peers -> player_metrics
  -> team_summary -> team_record, in that order; the Adolfsson-style
  crash happens inside `compute_and_write_player_metrics` BEFORE any
  player document is written (the reconciliation check runs before the
  write loop), so a crash there leaves every already-on-disk player
  document simply stale, never partially written or corrupted -- same
  is true of the equivalent NHL order. A full transactional (all-or-
  none) redesign across `run`/`run_pwhl` so a crash never leaves ANY
  document stale relative to its siblings would be a much larger,
  riskier change than this task's narrow scope -- **deliberately not
  attempted; this gap stays open.** Pipeline: 903 passed (up from 831)/
  ruff clean; `scripts/tests/test_refresh.sh` 90 passed (up from 86);
  `scripts/tests/test_install_launchd.sh` 14 passed (unaffected,
  confirmed not just assumed). **Offline recovery, same task:** real
  `data/nhl/` and `data/pwhl/` both recomputed end-to-end offline
  (NHL career baselines bridged via `migrate-career-baselines` 23 ->
  24 first; both leagues' player-metrics/team-summary recomputed
  directly against already-on-disk games/peers/shifts/shots via a
  `max_calls_per_run=0`-capped source, confirming zero live calls were
  actually attempted) -- real PWHL `data/pwhl/players/305.json` (Nina
  Jobst-Smith) now correctly shows 5 games/1G/5A/6P (was stuck stale
  at 4 games/0G/3A/3P before this recompute), and Adolfsson's own doc
  shows exactly the designed shape (`games: 3`, `avg_toi_seconds:
  null` -- `raw_sum`'s existing, pre-existing, correct fail-closed
  behavior for a mixed-null window, not a new bug -- and her game-398
  entry carries the new `toi_unavailable_reason` text). `check_
  team_record_completeness` passes clean against the real recomputed
  PWHL data (5 games played, 5 game files on disk, agree). Site:
  `site/sample-data/` fully regenerated via a real `--source fixtures`
  pipeline run under an isolated `io_paths.DATA_DIR` monkeypatch
  (never touching real `data/`, same established convention);
  `site/tests/fixtures/all-live/{nhl,pwhl}/...` copied from the real,
  now-schema-24 recomputed `data/` (same single-player-per-league
  shape as before -- confirmed team_summary leader lists referencing
  players outside that fixture's own `players/` dir is the
  pre-existing, tolerated convention, not something this round
  introduced); `wrong-schema-version/nhl/players/8481523.json` hand-
  patched again with `toi_unavailable_reason: null` on every game
  entry, same established exception (deliberately shape-complete-but-
  wrong-version by design). A full production build against the REAL
  `data/` dir (not sample-data) succeeds (62 pages); site: 260 passed
  (up from 237 pre-task), `npm run layout-check` clean (24 page/width
  combinations, real data). No live calls, no commits, no AI
  attribution added.
- **CI design + public GitHub Pages launch (2026-12-30).** Six-part
  task, building `.github/workflows/nightly.yml` end to end plus the
  pieces it depends on. **Zero live sports-API calls** this task; network
  was used only for the two things explicitly budgeted (reading
  docs.github.com, and `git ls-remote --tags` against the real upstream
  `actions/*`/`astral-sh/setup-uv` repos to resolve pinned SHAs -- plus
  one additional, closely-related fetch: `https://api.github.com/meta`
  for GitHub's own published SSH host public keys, cross-checked against
  its docs page's fingerprints, both confirmed to match exactly). No
  commits, no repos/keys/secrets/variables created on GitHub, no GitHub
  setting changed, no AI attribution added -- all per this task's own
  explicit constraints. **1. The workflow:** `schedule` (one cron,
  `37 8 * * *` UTC -- lands at 04:37 EDT or 03:37 EST either way, a non-
  round minute) + `workflow_dispatch` (`mode: canary|normal|catch-up`,
  `deploy: boolean`), no other trigger. The `schedule` path is gated at
  job level by `vars.NIGHTLY_ENABLED == 'true'` (a repo variable, not a
  secret) so merging/editing this file can never itself start live
  calls. Top-level `permissions: contents: read` only; a SEPARATE
  `deploy` job (`needs: refresh`) is the only place `pages: write`/
  `id-token: write` appear -- `actions/configure-pages` was deliberately
  left out (not confirmed required by GitHub's own docs for this
  recipe, and it would need `pages: write` on the wrong job to use).
  `concurrency: { group: wingdex-nightly, cancel-in-progress: false }`.
  Every `uses:` pinned to a real 40-hex commit SHA resolved via
  `git ls-remote` (`actions/checkout@v6`, `astral-sh/setup-uv@v7`,
  `actions/setup-node@v7`, `actions/upload-pages-artifact@v4`,
  `actions/deploy-pages@v4`), each with its tag in a trailing comment;
  `.github/dependabot.yml` added (github-actions/npm/uv ecosystems,
  weekly -- confirmed `uv` is a real, documented Dependabot ecosystem
  value, not `pip`). Steps: checkout (`persist-credentials: false`) ->
  uv+Node setup -> dependency install -> preflight (fails closed on a
  missing required secret or a still-placeholder
  `config/contact.json`) -> write a PINNED `known_hosts` from the
  newly-committed `.github/known_hosts-github.com` (GitHub's own real
  SSH host public keys, never `ssh-keyscan`) -> write the deploy key to
  a `chmod 600` temp file -> `scripts/state-restore.sh` -> `scripts/
  refresh.sh` (mode-specific flags; `WINGDEX_BASE_PATH`/
  `WINGDEX_SITE_URL` set from GitHub's own `GITHUB_REPOSITORY`/
  `GITHUB_REPOSITORY_OWNER` env vars, never hardcoded, never
  `${{ github.event.* }}` interpolated into a `run:` body) -> read
  `data/last-refresh.json`'s `outcome` (via a new, tiny standalone
  `scripts/read_refresh_outcome.py` -- an inline multi-line `python -c`
  heredoc in the YAML was tried first and is a REAL, confirmed bug: an
  unindented embedded script breaks a YAML block scalar's indentation
  rule and corrupts the whole document's parse, caught by this task's
  own lint test) -> upload the Pages artifact + save state (both gated
  on `outcome != 'failed'`, artifact additionally on `mode != 'canary'`)
  -> job summary (`scripts/build_job_summary.py`, its own small, tested
  script, same reasoning) -> `::warning::` on partial -> remove the
  deploy key (`if: always()`) -> fail the job (`exit 1`) last, on
  `outcome == 'failed'`. `deploy`'s own `if:` additionally requires
  `mode != 'canary' && (schedule || deploy-input true)`. **2. The
  canary:** NEW pipeline subcommand `wingdex-pipeline network-canary
  --league nhl|pwhl` (`cli.py`'s `network_canary`) -- a throwaway
  `RateLimitedSession(max_retries=0, max_calls_per_run=1)` hitting each
  league's cheapest fetch (NHL `club-schedule-season/{team}/now`, PWHL
  `scorebar`, neither needing a resolution call first), printing one
  JSON line (`league`/`user_agent`/`ok`/`http_status`/`error`) and
  exiting 0 (2xx)/1 (a real HTTP error status, e.g. a block -- NEVER
  retried, confirmed by test for both an already-non-retryable 403 AND
  an otherwise-retryable 429/503)/2 (no response at all). `scripts/
  refresh.sh` gained `--canary` (bypasses the min-hours gate
  deliberately -- a canary is an explicit probe, never silently
  skipped; skips build/node-npm-requirement; writes only the status
  file, which gained a `canary`/`canary_results` block in
  `build_status_json.py`). **3. State design:** measured the real
  `data/` tree (2026-12-30, 40/82 NHL games + 5/30 PWHL games played):
  NHL 8.2 MB, PWHL 2.0 MB, broken down by subdirectory with real
  per-file averages; full-season extrapolation ~14.3 MB NHL / ~8 MB
  PWHL, ~22 MB combined. Chose **orphan-commit-per-save, force-pushed**
  (not a periodic-squash scheme) for the private companion repo,
  specifically because every file this pipeline writes already carries
  its own `source_endpoint`/`fetched_at`/`raw_response_hash` provenance
  INSIDE the JSON itself (see `docs/ROADMAP.md`) -- nobody needs this
  repo's git history for anything, so keeping it would cost real disk
  for zero benefit; this way the repo's size stays ~22 MB indefinitely
  rather than compounding. Persists `data/{nhl,pwhl}/` wholesale (games,
  shots, shifts, peers, players, bio, career, team_summary/
  team_record); does NOT persist `data/schema/`, `data/
  league_capabilities.json`, `data/labels.json` (all deterministically
  republished every run from already-committed `config/`), or `data/
  last-refresh.json` (this run's own operational status, never state).
  New `scripts/state-restore.sh`/`state-save.sh`/`state-init.sh` --
  transport from `WINGDEX_STATE_REMOTE` (`git@host:...` or `file://...`
  for testing), fail closed (exit 2) if an SSH remote is given without
  a pinned `WINGDEX_STATE_KNOWN_HOSTS` (never falls back to
  `ssh-keyscan`-style TOFU). `state-save.sh` refuses (exit 0, a
  deliberate no-op) to save when `data/last-refresh.json` says
  `outcome: "failed"`, unless overridden. `scripts/tests/test_state.sh`
  (49 assertions) exercises the full save/restore/init cycle against a
  REAL local bare git repo over a `file://` remote -- zero network,
  zero SSH, same clone/push code paths a real `git@github.com:...`
  remote would use. **4. Pages build settings:** `WINGDEX_BASE_PATH`
  already existed; added `WINGDEX_SITE_URL` to `astro.config.mjs`'s new
  `site` option (confirmed via grep that nothing in this codebase reads
  `Astro.site` today -- set correctly anyway, costs nothing, avoids a
  future second pass). Built the real site with `WINGDEX_BASE_PATH=/
  wingdex/` and confirmed: 63 pages built, every asset/internal href
  correctly prefixed, zero raw JSON anywhere under `dist/` (html + css
  only). Added `src/pages/404.astro` (a REAL, previously-confirmed gap
  from `docs/HOSTING-OPTIONS.md` -- data-free by design, since it must
  render even when something else is badly wrong). Parametrized
  `tests/internal-link-check.test.ts` to strip the build's own
  `WINGDEX_BASE_PATH` prefix before resolving an href to a `dist/`-
  relative path (a REAL bug caught in the process: without this, the
  link-check false-positives every internal link the moment it runs
  against a non-default-base build) -- confirmed passing standalone
  under `/wingdex/`; the REST of the vitest suite was not parametrized
  (several unrelated tests hardcode an absolute `href="/leaders/"`-style
  assertion) since nothing in real operation ever runs the full `npm
  test` suite against a non-default base (`refresh.sh`/the workflow
  only ever run `npm run build`, never `npm test`, for a real deploy) --
  confirmed explicitly out of this task's actual scope, not silently
  skipped. Default-base `npm test` stayed fully green throughout (260
  passed, up from 260 -- the 404 page added a page, not a test). **5.
  Workflow lint tests:** new `pipeline/tests/test_nightly_workflow_lint.py`
  (27 tests) -- a REAL PyYAML parse of the live workflow file (new
  `pyyaml` dev dependency, used by nothing else in this pipeline),
  asserting every SHA pin, the permission split, the trigger set, the
  concurrency/schedule-guard/timeout/persist-credentials settings, zero
  `${{ github.event.* }}`/`${{ inputs.* }}` inside a `run:` body (comments
  that merely MENTION that pattern as documentation are stripped first --
  a real false-positive caught and fixed while building this), zero
  secret echoed, plus `.github/dependabot.yml`'s shape and
  `.github/known_hosts-github.com`'s real fingerprint match. **6.
  Docs:** this entry; `docs/PAGES-LAUNCH.md` (new -- CI design, the
  owner's 8 manual launch steps in order, failure modes, and the
  60-day-scheduled-workflow verbatim-quoted finding: "In a public
  repository, scheduled workflows are automatically disabled when no
  repository activity has occurred in 60 days," confirmed from GitHub's
  own live docs, with the documented (not automated -- automating it
  from inside a disabled workflow is circular) mitigation: any commit
  to the workflow file re-enables it); `docs/OPERATIONS.md` gained
  `--canary` documentation throughout (usage, status-file shape, exit
  codes) and a full "State design: the private companion repo" section
  (the real measured/extrapolated sizes above, transport, one-time
  setup); `docs/ROADMAP.md`'s "Provenance and the planned `data` branch"
  section rewritten as "Provenance and pipeline state" (the `data`-
  branch plan is explicitly superseded, cross-referenced rather than
  deleted, per this file's own running-log convention); README.md's
  stale "Phase 4 don't exist yet" status line and this file's own Stack/
  Open-items pointers fixed. Pipeline: 945 passed (up from 903)/ruff
  clean (one real, caught-and-fixed mistake along the way: a test's own
  assertion string, not the code under test, was missing a `**` and
  briefly failed for the wrong reason). Site: 260 passed (unchanged
  count, 404 page added). Bash: `test_refresh.sh` 109 passed (up from
  90), `test_install_launchd.sh` 14 passed (unaffected), new
  `test_state.sh` 49 passed. No live sports-API calls, no commits, no
  AI attribution added. **Owner's own remaining steps (code, not
  content -- see `docs/PAGES-LAUNCH.md` for the full sequence):**
  create the private companion repo + deploy key + two repo secrets,
  run `scripts/state-init.sh` once locally, set the Pages source to
  "GitHub Actions," run the canary once by hand, then a manual full run
  with deploy, then set the `NIGHTLY_ENABLED` repo variable to turn the
  schedule on. A real, resolving `config/contact.json` contact URL
  (flagged as outstanding by an earlier session) is still required
  before any of this can run for real -- the preflight step fails
  closed on this exact condition, by design.
- **Public-launch prep (2026-12-30): exposure scan, footer/About page,
  repo hygiene, owner checklist.** Zero live sports-API calls; network
  used only for reading docs.github.com. No commits, no GitHub actions,
  no history rewrites, no AI attribution. **Exposure scan (report
  only):** confirmed a REAL finding -- all 19 commits carry the owner's
  real personal email as both author/committer, under two display
  names sharing that one address (matches and extends
  `docs/HOSTING-OPTIONS.md` section 3's earlier 17-commit snapshot).
  `git grep`/history scan found zero personal emails, phone numbers, or
  street addresses in any tracked file's CONTENT; the real local dev
  path (`/Volumes/Earth/Code/wingdex`) appears in `docs/
  HOSTING-OPTIONS.md` and history but names no username, so it's left
  as-is (informational, not identifying). No secrets or private-key
  material anywhere. The PWHL feed's public client key
  (`446521baf8c38984`) is confirmed, documented non-secret (publicly
  embedded in the PWHL's own site, `docs/DATA-SOURCES.md` 2.9.4) --
  present in `sources/pwhl.py` and two fixtures by design, needs no
  remediation. `.git/config`'s remote URL names the account but is
  local-only, never pushed. **Sample data / fixtures review (report
  only):** `site/sample-data/` (332K, 17 files) and `site/tests/
  fixtures/` (388K, 13 files) are the pipeline's own COMPUTED documents
  (player_metrics-shaped), not raw API payloads -- real player
  names/stats, but nothing beyond what the live public site itself
  will show for every real player once launched; `pipeline/tests/
  fixtures/` (640K, 33 files) are trimmed-but-real raw API responses,
  public league stats only, no personal data. **Recommendation: keep
  all of it as-is** -- it pre-exposes nothing the live site won't
  already show, and synthetic replacement would be real engineering
  work for no actual privacy benefit. **Footer + About page (built):**
  `config/labels.json` gained `footer` (non-affiliation notice --
  reworded to also name HockeyTech, non-commercial statement, data-
  source note, About-link text, the PWHL/HockeyTech required
  attribution strings) and `about` (title, what-the-site-is, data-
  source, update-cadence, a data-as-of-stamp pointer, a methods link to
  `docs/METRICS.md` on GitHub, a report-a-problem link to the repo's
  Issues page) blocks -- ALL footer/About copy now lives in config, not
  hardcoded in `.astro` files (`Footer.astro` rewritten to read from
  `loadLabels(league).footer`; new `site/src/pages/about.astro`, a
  single league-agnostic route, deliberately data-free beyond
  labels.json, same "must render even when something's badly wrong"
  reasoning as `404.astro`). `lib/urls.ts` gained `aboutHref()` (no
  league param -- one shared page). `CURRENT_SCHEMA_VERSION` untouched
  (labels.json isn't part of that versioning). Confirmed no logos exist
  anywhere in the site (no `site/public/`, zero image files). New
  `site/tests/public-launch.test.ts` (9 tests): every built page
  carries the non-affiliation notice, the non-commercial statement, and
  an `/about/` link; zero `<img>` elements anywhere in `dist/`; the
  About page itself renders and links out correctly. One real,
  pre-existing test fragility fixed in passing: `attribution.test.ts`'s
  apostrophe-matching regex assumed a single-character HTML escape,
  which breaks once the same text is rendered from a `labels.json`
  string (Astro emits `&#39;`, a 5-character entity, for runtime text
  differently than for static template text) -- widened to match either
  form. `npm run layout-check` extended to cover `/about/` (PAGES array
  in `layout-check.mjs`). Site: 269 passed (up from 260), 26
  layout-check combinations (up from 24), 64 pages built (up from 63).
  Pipeline: 945 passed/ruff clean, unaffected (labels.json change is
  pure data, re-validated and republished via the existing
  `publish_labels()` -- a pre-existing, unrelated indentation
  inconsistency in `linemates_heading_defense` got normalized as a
  harmless side effect of the re-serialize). The four labels.json
  mirrors (`data/labels.json`, `site/sample-data/labels.json`,
  `site/tests/fixtures/{all-live,invalid-player}/labels.json`)
  hand-synced per the established convention. **Repo hygiene:** added
  `SECURITY.md` (private vulnerability reporting via GitHub's own
  feature, scope, no SLA promised -- honest, one-person-hobby-project
  framing). `.github/dependabot.yml` already existed (prior task). Did
  NOT add a `LICENSE` -- owner's call, options listed for him instead
  (see below). Fixed a stale `.gitignore` comment still describing the
  superseded `data`-branch plan (now correctly describes the private
  companion repo). Fixed two more stale "Phase 4 doesn't exist yet"
  lines caught by a fresh grep (`docs/OPERATIONS.md`'s intro paragraph,
  `docs/HOSTING-OPTIONS.md`'s name-scan-checklist item 8) that an
  earlier task's own sweep had missed. **Owner launch checklist:**
  `docs/PAGES-LAUNCH.md` gained a new "Public launch" section -- 2FA/
  passkey, a `--mirror` backup, the exact (placeholder-substituted,
  never-committed) `git filter-repo --mailmap` recipe to rewrite the
  real personal email to a GitHub noreply address BEFORE the first
  public push (confirmed necessary by this task's own exposure scan,
  confirmed forward-only per GitHub's docs otherwise), repo creation +
  push, the full repository-settings list (branch protection/ruleset,
  Actions-permissions allowlist, fork-PR-approval requirement, default
  `GITHUB_TOKEN` read-only, secret scanning + push protection,
  Dependabot alerts, private vulnerability reporting, Pages source +
  HTTPS), and pointing `config/contact.json` at the real repo's Issues
  URL once it exists (with the exact `--check` command to confirm it
  flips from `placeholder` to `real`). Deliberately gives a PLACEHOLDER
  in the mailmap recipe rather than the owner's literal real email --
  writing his real address into a file meant to be committed would
  recreate the exact leak this section exists to prevent. **Decisions
  for the owner (not made by this task):** ~~(1) the placeholder project
  name "wingdex" -- `SITE_NAME` (`site/src/config/site.ts`) and the
  GitHub Pages base path both derive from whatever the repo is actually
  named; a rename before public launch is a two-line change, after
  launch it breaks every existing external link into the site.~~
  **Resolved, see the two-brand-config entry near the end of this list
  (2027-01-01): the repo name and every GitHub Pages URL path are
  locked to `wingdex` always, regardless of league; the on-page brand is
  "Wingdex" for NHL and "ClutchStack" for PWHL, both config-driven
  (`config/leagues.json`'s per-league `brand` block + top-level
  `project_slug`) via `site/src/lib/brand.ts` -- not a placeholder
  awaiting a decision. `SITE_NAME`/`site/src/config/site.ts` no longer
  exist.** (2)
  License choice -- none added, per instruction; MIT (permissive, lets
  anyone reuse the code, which is probably fine for a fan-stats site
  with no proprietary value) / AGPL or similar copyleft (forces anyone
  who runs a modified public copy to also share their source -- probably
  overkill for this) / "all rights reserved" / no LICENSE file at all
  (GitHub's default: others can view and fork, but have no legal
  permission to reuse the code -- the most restrictive option,
  consistent with doing nothing). (3) Confirm the exact GitHub noreply
  email format from his own Settings -> Emails page before running the
  mailmap command (not independently confirmable from outside his
  account). No live calls, no commits, no AI attribution added.
- **Two-brand config (2027-01-01).** The site now shows a different
  on-page brand per league -- **Wingdex** for NHL pages, **ClutchStack**
  for PWHL (Clutch) pages -- two views of this one unofficial,
  non-commercial fan project, never two separate sites. The repo name
  and every GitHub Pages URL path stay **`wingdex`, always**,
  regardless of which brand is showing -- that decision is now final,
  not the open item the public-launch-prep entry above used to flag
  (struck through there, cross-referenced here). **Config, not
  constants:** `config/leagues.json` gained a top-level `project_slug`
  ("wingdex" -- the repo/URL identity) and a per-league `brand` block
  (`name`/`wordmark`/`tagline` -- e.g. NHL's `{"name": "Wingdex", ...}`,
  PWHL's `{"name": "ClutchStack", ...}`), both schema-validated
  (`data/schema/league_capabilities.schema.json` gained `project_slug`
  at the document root and a required `brand` sub-schema per league
  entry) and republished verbatim to `data/league_capabilities.json`
  the same way every other field on that file already is. Internal
  identifiers are unchanged by this task, per its own scope: the Python
  package (`wingdex_pipeline`), folder names, env var names
  (`WINGDEX_BASE_PATH`/`WINGDEX_DATA_DIR`/`WINGDEX_SITE_URL`), and every
  test name all still say "wingdex" -- only user-visible branding
  changed. **Pipeline:** `league_config.py` gained `project_slug()`/
  `brand(league)`; `http.py`'s honest User-Agent product token (used to
  be the hardcoded literal `"wingdex-fan-analytics"`) now derives from
  `project_slug()` via a new `_project_slug_or_fallback()` (same
  fallback-to-a-hardcoded-constant posture as the existing contact-URL
  fallback, so `http.py` can still build SOME honest User-Agent if
  `config/leagues.json` is ever unreadable) -- the contact URL itself is
  unchanged, still read from `config/contact.json`, and both the
  placeholder warning (`_warn_if_placeholder_contact`) and
  `scripts/install-launchd.sh`'s refusal check keep working exactly as
  before (neither depends on the product-token change). Real value
  today: `project_slug` is `"wingdex"`, so the real, on-the-wire
  User-Agent string is byte-identical to before this task
  ("wingdex-fan-analytics/0.1 (+https://example.invalid/wingdex-contact;
  ...)") -- this task changes WHERE that token comes from, not its
  current value. **Site:** `site/src/config/site.ts`
  (`SITE_NAME`/`SITE_TAGLINE`) is deleted; a new `site/src/lib/brand.ts`
  exports `brandFor(league)`, reading the per-league `brand` block off
  the already-loaded, already-validated `data/league_capabilities.json`
  (via `leagueEntry`) rather than a second config file. `Header.astro`'s
  site-name link, `Layout.astro`'s `<title>` (`"<Page> · <Brand>"`) and
  `<meta name="description">`, and `Footer.astro`'s
  `<strong>{brand}:</strong>` line all read `brandFor(league)` now
  instead of the old shared constant -- zero new CSS: the wordmark
  reuses `.site-name`'s existing league-themed `--text`/`--link`
  tokens, so it was already "styled in each league's palette" per
  `global.css`'s own per-league color tokens, and `tests/contrast.test.ts`
  needed no new (foreground, background) pairs. The shared `/about/`
  page now opens with an explicit sentence naming both brands as "two
  on-page views of one unofficial, non-commercial fan project," and
  gained the PWHL/HockeyTech required attribution lines (reused from
  `labels.json`'s existing `footer` block) alongside its existing
  NHL-API data-source sentence, so attribution for both leagues appears
  there too, not just in the per-league footer. `config/labels.json`
  itself needed **no** schema or content change -- its footer/about
  copy was already deliberately brand-agnostic text (per that schema's
  own description), exactly the design this task needed. **Tests:** new
  `site/tests/brand.test.ts` -- every built NHL page (every route except
  the shared `/about/` and `/404.html`) contains "Wingdex" and never
  "ClutchStack" in its header/title/footer/body; every built PWHL page
  the reverse; `/about/` contains both and the "one unofficial,
  non-commercial fan project" sentence, plus both leagues' attribution.
  `tests/layout.test.ts`'s one literal `>wingdex<` header assertion
  fixed to `>Wingdex<` (a real, now-updated expectation, not a new
  bug). New pipeline tests: `test_league_config.py`'s
  `TestProjectSlugAndBrand`, `test_http.py`'s `TestUserAgentProjectSlug`
  (derivation + an unreadable-`leagues.json` fallback, mirroring the
  existing contact-URL fallback test's shape). **Fixture/sample-data
  regeneration, normal offline republish (no live calls, no hand-
  editing):** `data/league_capabilities.json` republished via
  `league_config.publish_league_capabilities()` against the edited
  `config/leagues.json`, then copied verbatim to
  `site/sample-data/league_capabilities.json` and both
  `site/tests/fixtures/{all-live,invalid-player}/league_capabilities.json`
  -- the latter two were found to be SEVERAL tasks stale already (missing
  `team_standings`/`team_vitals`/`streak_form`/`shot_zones`/
  `team_summary` fields added by earlier, unrelated tasks), a
  pre-existing drift this task's republish fixes as a side effect, not
  something newly introduced. Pipeline: 952 passed (up from 945)/ruff
  clean. Site: 284 passed (up from 269), 64 pages built against the real
  `data/` dir (up from 62 -- the `/about/`/`/404.html` pages from the
  prior two tasks were already counted; the increase here is test-file
  count, not route count), `npm run layout-check` clean (26 page/width
  combinations), external-refs check clean. **Flagged for the owner, not
  fixed (out of this task's scope):** `config/labels.json`'s `about`
  block's `methods_link_url`/`report_problem_url` point at
  `github.com/zacharyjameson/wingdex/...` -- a real GitHub username-
  looking string in a committed, schema-validated config file, which
  doesn't match this project's own "no personal name" rule for
  public-facing text (see the public-launch-prep entry's exposure-scan
  language above). This predates this task (added by the footer/about
  task, 2026-12-30) and this task did not change those two URLs. No live
  calls, no commits, no AI attribution added.
