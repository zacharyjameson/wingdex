# Roadmap

This is a list of work that is explicitly **deferred**, not forgotten.
Nothing here is built yet. It's written down so later phases don't
accidentally re-litigate scope decisions already made, and so a future
contributor (including a future version of whoever is reading this) can
tell "we decided not to do this yet" apart from "nobody thought of this."

## Operating principle

**wingdex stays a static site, free of secrets, run for $0.** Every item
below, if and when it's ever built, has to fit inside that constraint:
GitHub Actions (free tier) for the pipeline, GitHub Pages for hosting, no
paid APIs, no servers, no secrets committed or required. If a deferred
item can't be done that way, the right response is to say so and scope
it down -- not to quietly introduce a paid dependency, a server, or a
secret to make it work.

## Deferred items

- **Prior seasons on player pages -- partly built.** Every rankable
  skater/goalie stat now carries a `career` view (see `docs/METRICS.md`'s
  "Season vs. career baseline" section and `metrics/career.py`): a
  single ratio-of-sums rate across every prior completed regular
  season, compared against this season's own rate, with an honest
  status for a true rookie (`no_prior_seasons`) or a career too short
  to trust yet (`not_enough_career_data`). **Still deferred:** any
  actual multi-season history chart or table (season-by-season rows a
  reader could scroll through) -- the career view is a single number,
  not a timeline. Also deferred: a league-wide percentile *over time*
  (comparing this season's percentile against where he historically
  ranked, season by season) -- no historical peer-pool snapshots exist
  or are planned to be stored, so "percentile" only ever means
  "percentile against this season's league," never a prior one. A
  shorter "last 3 seasons" baseline (instead of full career) is a
  plausible later variant if full-career norms turn out to wash out
  real recent form changes (aging curves, role changes) -- not built.

- **No trend line chart on the player page.** `data/nhl/players/<id>.json`
  carries a single rolling-window value and a single season value per
  stat -- not a per-game or per-week series. Building a real line chart
  would need the pipeline to additionally emit a time-indexed array
  (e.g. one rolling value per game date, or a weekly bucket) into the
  player document, which doesn't exist yet. The player page shows the
  last-10-vs-season-vs-career comparison as numbers and text instead
  (see `docs/METRICS.md` "Player metrics").

- **PWHL / Detroit Clutch full pipeline.** Only a Phase 0 data probe
  exists (`docs/DATA-SOURCES.md` section 3) confirming the
  HockeyTech/LeagueStat feed's shape and its real gaps (no per-game
  skater TOI, no giveaways/takeaways at game granularity). The
  league-capability config (`config/leagues.json`) already has a
  `pwhl` entry with `status: "probed_only"` specifically so this can be
  added later without restructuring the schema -- see "Adding a new
  league" in `docs/ARCHITECTURE.md`. **Follow-up read-only probe, 2026-12-17**
  (`docs/DATA-SOURCES.md` 2.9): reconfirmed the gaps against the live,
  just-started 2026-27 season (244 skaters, 17 goalies league-wide, 1-4
  games played each; Clutch 2 of 30 games played). Per-game point/shot/
  hit/block/PIM/+/- stats and a last-10 trend of those *raw counts* are
  feasible now; any per-60 rate and the `giveaway_takeaway_diff` stat
  are not (per-60 drops to season-level only, no per-game TOI to
  normalize by; giveaways/takeaways don't exist in this feed at all).
  Found one concrete term: the feed's own response carries a required
  attribution/copyright line that would need to appear on any page
  built from it. Still implemented nothing -- probe only.

- **Projected lines of the night -- deferred (2026-12-17), not just the
  shift-data version.** The hand-maintained `data/lines.yml` home page
  (and its schema/validation/tests) was removed outright and replaced
  with a fully pipeline-computed team overview (season leaders + form
  highlights -- see `docs/METRICS.md`'s "Home page: team overview"). A
  "lines of the night" feature, hand-maintained OR derived, could come
  back later as a separate page or section, but it is not on the home
  page today and nothing currently builds toward it.

- **Lines derived from shift data.** Even if hand-maintained projected
  lines return (see above), actually deriving real deployed line
  combinations from raw shift-chart data is a materially harder data
  problem (shift overlaps, special teams, mid-game juggling) and stays
  out of scope until explicitly prioritized.

- **Expected-goals (xG) models.** No shot-quality or expected-goals
  modeling exists or is planned near-term. This would require either a
  licensed shot-location dataset or building a model from the NHL's own
  play-by-play shot coordinates, plus a whole additional honesty
  discussion (xG models are easy to overstate confidence in). Deferred.

- **Contract / salary analysis.** Explicitly out of scope for this
  project. Salary data is a different licensing and sourcing problem
  from on-ice stats, and "is this player worth his contract" is a
  different (and more opinion-laden) product than "how is this player
  performing" to begin with.

- **Deployment / TOI-context analysis.** Things like zone-start
  percentage, quality-of-competition, or quality-of-teammates
  adjustments. These make a per-60 rate more interpretable but add real
  modeling complexity and a new layer of "trust me" that the plain-
  language philosophy of this project is cautious about introducing
  without a clear plan for explaining it honestly.

- **"Defensive pylon" style archetype.** Considered alongside the other
  style archetypes (`metrics/style.py`) and explicitly NOT built: a
  genuinely weak defensive player (not just a quiet one -- that's
  `under_the_radar`/`cardio_merchant`, and a bad-on-ice-results quiet
  player over a last-10 window is `defensive_black_hole`) is a claim
  this pipeline can't honestly support with box-score stats alone -- it
  would need on-ice/shift data (who's on the ice for shot attempts
  against, zone starts, etc.) this pipeline doesn't have. Revisit only
  if/when real on-ice data becomes available.

- **A separate Databricks lab project.** Explicitly noted here because
  it has come up in conversation: **this is a different project**, not
  part of wingdex, and not something wingdex's $0/static/secret-free
  constraint applies to (nor should wingdex's constraint be loosened to
  accommodate it). Mentioned only so it isn't confused with a wingdex
  roadmap item.

- **A mobile app.** No plans beyond a responsive static site. A native
  or wrapped mobile app is a different distribution model with its own
  costs (app store accounts, review processes, possibly real money) that
  would conflict with the $0 constraint unless scoped very carefully --
  not pursued.

- **Fights/badges.** "Ready to rumble!" -- never built. Mentioned here
  so it isn't lost: no fight data is ingested and no badge system
  exists on any page today.

- **Site search, a charting library, and a backend.** None of the three
  exist. Search isn't needed yet at this scale (one team, ~27 skaters +
  goalies); a chart library is blocked on the no-trend-line-chart item
  above (there's no time-series data to chart yet); a backend would
  break the $0/static/no-secrets constraint this project is built
  around and isn't planned.

## Moved from the main README (2026-12-18)

Not rewritten in the move -- these two sections used to live in
README.md and are pasted here verbatim.

## Nightly automation and deployment

**Built (2026-12-30): `.github/workflows/nightly.yml`**, the real GitHub
Actions workflow (`schedule` + `workflow_dispatch`, a `canary`/`normal`/
`catch-up` mode, Pages deploy) -- see `docs/PAGES-LAUNCH.md` for the
owner's setup steps, the workflow's own trigger/permission/guard design,
and its failure modes. It calls `scripts/refresh.sh` rather than
reimplementing its logic, restoring/saving pipeline state from/to a
private companion repo around that call (see `docs/OPERATIONS.md`'s
"State design: the private companion repo" -- this replaced the `data`
branch idea originally sketched here; see "Provenance and pipeline
state" below). **What already existed before this (2026-12-25):
`scripts/refresh.sh`**, the one script that runs both leagues' pipeline
refresh, the offline recompute/completeness/schema validation, and an
atomic site build+swap, in one call -- runnable by hand, from macOS
launchd (`scripts/install-launchd.sh`), from cron/systemd on Linux, or
now from that workflow (see `docs/OPERATIONS.md`). It implements the
fail-closed/non-blocking contract described below for a single local or
scheduler-driven run (per-league independent failure, atomic swap that
never leaves `site/dist/` missing or half-written, a machine-readable
`data/last-refresh.json` status file). The **contract** below is what
both `refresh.sh` and the workflow around it honor:

- **Fail closed -- with one deliberate, narrow exception.** If any
  pipeline run exits non-zero for any reason (a live fetch failing --
  see `docs/DATA-SOURCES.md` 1.9 for a real example that happened
  during development -- a schema validation failure, anything), the
  workflow must **not** publish whatever partial output exists. It
  should stop, surface the failure loudly (a red GitHub Actions run is
  the right outcome, not a silently swallowed error), and leave the
  site serving last night's data. Never "publish whatever we got, it's
  better than nothing" -- stale data that's honestly stale is fine;
  silently wrong data is not. **The one exception, by design:** a
  per-player career-baseline fetch failure (see "Career baseline
  fetches are non-blocking" below) does NOT exit the run non-zero --
  it's a handled, honest degraded state (`career_baseline_unavailable`
  on the affected player's career comparisons), not a run failure.
  Peer-table, boxscore, and league-wide fetch failures still fail
  closed exactly as described here -- this exception is scoped to
  career baselines only.
- **Never a partial write, by construction, already.** Every writer in
  this pipeline (`peers.py`, `metrics/career.py`,
  `metrics/player_metrics.py`, `ingest.py`) fetches and fully validates
  a document before writing it, and writes only after that validation
  succeeds -- there is no code path that overwrites an existing,
  good file with a half-fetched one. `peers.py`'s two files
  (skaters/goalies) are written together or not at all -- see
  `test_peers.py::TestRefreshLeaguePeersFailsClosed`. A career baseline
  works the same way for a successful fetch (never a half-written
  file), and never touches, rolls back, or invalidates another
  player's already-written file either way (see
  `test_career.py::TestEnsureCareerBaselinesNonBlockingFetchFailures`
  and `TestEnsureCareerBaselinesFailClosedOnBadData` for the regression
  tests pinning this down). So "fail closed" at the workflow level is
  really just "don't publish a commit from a run that exited non-zero"
  -- the pipeline side of this guarantee already holds.
- **Career baseline fetches are non-blocking against operational
  failures, never against bad data (owner-approved design, modeled on
  the real `docs/DATA-SOURCES.md` 1.9.3 incident).** A per-player
  career fetch can fail for a purely operational reason -- the live API
  rejecting requests, a connection error, this project's own HTTP
  client hitting its call budget or circuit breaker. That must not
  block every OTHER player's page from publishing tonight, or the
  whole site goes stale over one broken endpoint. So `metrics/career.py`'s
  `ensure_career_baselines` catches ONLY the fetch call itself: a
  failure there is recorded (not raised), and the loop moves on to the
  next player. A player with no existing on-disk baseline whose fetch
  failed this run gets an explicit `career_baseline_unavailable` status
  on every career comparison (see "Season vs. career baseline" below)
  -- distinct from `not_enough_career_data` (we successfully fetched
  and his career really is short) and from the generic `no_data`. A
  player who ALREADY has a good baseline from an earlier run this
  season is never touched by this at all, no matter what happens to
  other players in the same run -- see `career_doc_path`/
  `_existing_baseline_if_current`. A **circuit breaker**
  (`CAREER_FETCH_CIRCUIT_BREAKER_THRESHOLD`, 3 consecutive failures,
  shared across skaters and goalies) stops spending live calls once
  it's clear something is systemically broken, not just one unlucky
  player -- without it, a broken career endpoint would still cost one
  live call per new player every single run, same as the real incident.
  Everything AFTER a successful fetch -- parsing the response, building
  the document, schema validation -- stays OUTSIDE that non-blocking
  catch and fails closed exactly like every other writer in this
  pipeline: "couldn't get the data" degrades gracefully, "got bad data"
  never does.
- **Career fetches match players by NAME, not by ID -- a real risk
  surface, not a solved problem (resolved 2026-12-18, see
  `docs/DATA-SOURCES.md` 1.9.3).** The career-history endpoints
  (`skater/summary`, `skater/realtime`, `goalie/summary`) reject a
  `playerId` filter outright (confirmed broken, no workaround found).
  The only working replacement found is `likeIgnoreCase "%name%"` -- a
  case-insensitive **substring** match on `skaterFullName` /
  `goalieFullName`, which is **not guaranteed unique**. Two players who
  share a name, or where one name is a substring of another's, could in
  principle collide. The actual safety net is that every fetched row is
  checked against the requested `playerId` AFTER the fact
  (`metrics/career.py`'s `_matching_rows`) -- a response that doesn't
  contain our player is a non-blocking fetch failure
  (`NameFilterMismatchError`), never silently accepted. That check
  catches a *wrong* match; it does nothing for a name so generic it
  pulls in rows for more than one real player while still including
  ours -- that failure mode has not been observed and is not otherwise
  guarded against. Treat this as a known, open risk, not something this
  design has closed off.
- **"Last good data" means whatever GitHub Pages already has deployed.**
  The workflow only deploys on an `ok`/`partial` outcome (see
  `docs/PAGES-LAUNCH.md`) -- a failed run simply doesn't deploy, so Pages
  keeps serving the last build that did. State (see "Provenance and
  pipeline state" below) is only ever saved back to the private
  companion repo on that same `ok`/`partial` condition too, so a failed
  run's broken output is never persisted for the *next* run to
  accidentally build on, either.
- **An on-demand contract canary, separate from the nightly run.**
  `wingdex-pipeline canary` (see `contract_canary.py`) makes a small,
  fixed number of cheap live calls and checks that each endpoint this
  pipeline depends on still returns the shape our parsing code
  actually reads -- a loud, specific "this field disappeared" instead
  of a bare `KeyError` buried in a stack trace. It is deliberately
  **not** part of the nightly `run` command (never spend extra live
  calls validating shape on every single run); it's a separate tool to
  run by hand, or to eventually wire into a low-frequency, independent
  CI job that alerts without touching real data. It checks response
  *shape*, not every exact query variant -- see its module docstring
  for why that's a deliberate scope limit, not an oversight.


## Provenance and pipeline state

**Superseded (2026-12-30): there is no `data` branch.** This section
originally planned to publish generated output to a dedicated `data`
branch of this same public repo. The owner decided instead on a small,
**private** companion git repo that GitHub Actions restores from at the
start of a nightly run and saves back to at the end -- see
`docs/OPERATIONS.md`'s "State design: the private companion repo" for
the full design (what persists, what's rebuilt every run, the
single-orphan-commit-per-save scheme and its real size numbers) and
`docs/PAGES-LAUNCH.md` for the one-time setup. The provenance fields
described below are unaffected by that change -- they live inside each
JSON file's own content either way, not in which repo or branch holds
the file.

Per-game files carry three fetch-provenance fields, required by their
schema (`data/schema/game_player_stats.schema.json`):

- `source_endpoint` -- the exact URL called (e.g.
  `https://api-web.nhle.com/v1/gamecenter/2026020521/boxscore`).
- `fetched_at` -- ISO 8601 UTC timestamp of the fetch.
- `raw_response_hash` -- sha256 hex digest of the raw response body,
  hashed *before* parsing (so it proves the derived file matches exactly
  what the API returned, not some reserialized approximation of it).

Career baseline files (`data/nhl/career/<as_of_season>/<player_id>.json`)
carry the same three fields per source call, inside a `sources` array
(two entries for a skater -- `skater_summary` + `skater_realtime` --
one for a goalie), since building one career document means combining
more than one API response. These files are also the one place in this
pipeline that's **immutable within a season**: every other derived
file can be legitimately regenerated by a later run (a new game played,
a refreshed peer table), and a career baseline is too -- but only once
a season, at rollover, not every run. The season a baseline excludes
(`current_season_excluded`) is baked into its directory, so a stale
prior-season baseline is never silently reused once that season ends
-- see `metrics/career.ensure_career_baselines`'s "never refetch an
existing file *for the current season*" rule, and `io_paths.career_dir`.

Each file needs to stand on its own wherever it ends up living, traceable
without relying on anything's commit history -- this is exactly why these
fields are baked into the file's own content rather than left to git
metadata. In this repo (`main`/`develop`), none of that generated output
is committed -- `data/nhl/`, `data/pwhl/`, and the two republished
top-level JSON files are gitignored (see `.gitignore`); only
`data/schema/` (the contract) and `config/leagues.json`/
`config/labels.json` (hand-maintained) are. Running the pipeline locally
still writes real files to `data/nhl/`/`data/pwhl/` on disk -- they just
won't show up in `git status` as something to commit. In CI, that same
gitignored output is what the private companion repo (see above) persists
across nightly runs.

