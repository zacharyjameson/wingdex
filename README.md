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

Total running cost is $0: GitHub Actions (free tier) for the nightly
pipeline, GitHub Pages for hosting, no paid APIs, no servers, no secrets.

> **Status:** Phase 1 (pipeline), Phase 2 (per-player metrics), and Phase 3
> (the site, as a walking skeleton -- see "Run the site locally" below) are
> done. Nightly automation and GitHub Pages deployment (Phase 4) don't
> exist yet -- this README documents what's built so far and says clearly
> where things are "not yet implemented."

*(Screenshot placeholder -- add once the site exists in Phase 3.)*

## What exists right now

A Python pipeline that:

1. Fetches finished Detroit Red Wings games from the NHL's unofficial
   API and writes one validated JSON file per game with every skater's
   and goalie's stats from that game, plus fetch provenance
   (`source_endpoint`, `fetched_at`, `raw_response_hash` -- see
   "Provenance and the planned `data` branch" below).
2. Fetches league-wide season-to-date stats for every NHL skater and
   goalie and writes two validated JSON "peer table" files -- the raw
   material a later phase will rank players against.
3. Validates every file it writes against a JSON Schema before writing
   it, and validates its own league-capability config the same way.
4. Is idempotent: re-running it only fetches games it hasn't already
   written to disk; league peer tables are always refreshed (season
   totals change every game night).
5. Rate-limits, retries with backoff, and caps itself: see "HTTP client
   hygiene" below.
6. Computes one validated per-player JSON file for every player who has
   appeared in an ingested game: a season value and percentile rank (or
   an honest "limited sample" status) per stat, a rolling
   last-10-games-vs-season trend with a plain up/down/"no clear change"
   label, an optional "On fire"/"Ice cold" form tag for a stat that's
   both ranking well and clearing that trend check, a season-vs-career
   comparison, and a plain-language "what kind of game he plays" style
   archetype (season and last-10). See "Player metrics" below.

A static Astro site (`site/`) that renders that output: a home page of
hand-maintained "projected lines of the night" with a small form-chip
indicator per player (no analysis on the home page), a page per player
with ranked stats, trend, career comparison, form tags, and style, and a
players index. See "Run the site locally" below.

What it does *not* do yet (by design, not oversight):
- No nightly GitHub Actions schedule or GitHub Pages deployment (Phase 4).
- No trend line chart on the player page -- the data contract doesn't
  carry a per-game/per-week series yet (see "Run the site locally").
- No PWHL/Detroit Clutch ingestion -- only a Phase 0 data probe exists
  (see `docs/DATA-SOURCES.md`); the schema is already league-agnostic so
  this can be added later without restructuring (see "Adding a new
  league" below).

## Prerequisites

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
  -- see "Run the site locally" below). No other Node-version-specific
  code exists.

## One-time setup

```sh
cd pipeline
uv sync --extra dev
```

This creates `pipeline/.venv` and installs `requests`, `jsonschema`,
`pytest`, and `ruff`. Nothing is installed outside `pipeline/.venv` and
nothing requires elevated permissions.

## Running the pipeline locally

All commands below run from the `pipeline/` directory.

**Offline, against committed fixtures (no network, safe to run anytime):**

```sh
uv run wingdex-pipeline run --source fixtures
```

This is what the test suite effectively exercises end-to-end, using the
small real-but-trimmed fixtures in `pipeline/tests/fixtures/nhl/`. It
writes into the real `data/` directory, so you'll see a handful of files
appear/update there using real (if old/trimmed) data -- that's expected
and safe to do repeatedly. **These generated files are gitignored on this
branch** (see "Provenance and the planned `data` branch" below) -- `git
status` should stay clean after running this.

**Live, against the real NHL API:**

```sh
uv run wingdex-pipeline run --source live --team DET
```

This is polite but not instant: it rate-limits itself to roughly 1
request/second and sends a descriptive User-Agent (see
`pipeline/wingdex_pipeline/http.py`). A full run against the current
season is on the order of 40-55 calls (one per not-yet-ingested finished
game, plus ~19 calls to paginate the league-wide peer tables -- see
"How league-wide peers are sourced" below) -- expect it to take under a
minute on a normal night once the season's backlog has been ingested
once.

`--team` defaults to `DET`; the code isn't Red-Wings-specific (any NHL
team abbreviation works), but v1 only ever runs it for DET.

**On-demand: does each endpoint still look like we expect?**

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

### HTTP client hygiene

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

## Running the tests and linters

```sh
cd pipeline
uv run pytest        # 356 tests, all offline, no network ever
uv run ruff check .  # lint
```

Tests never hit the network -- they read the same committed fixtures
described above. If the NHL changes a response shape, the fix is: re-probe
the live API, update `docs/DATA-SOURCES.md`, regenerate the fixtures from
the new real response, then update the parsing code until tests pass
again. Never hand-edit a fixture to make a test pass without a real
response behind it.

## Editing `data/lines.yml`

The home page's "lines of the night" are **hand-maintained, not pipeline-
generated** -- see `docs/ROADMAP.md`'s "Lines derived from shift data" item
for why this is deliberate (actually inferring deployed lines from shift
data is a materially harder problem, out of scope for v1). Before each
game, edit `data/lines.yml` by hand:

1. Find the real playerIds for tonight's roster:
   ```sh
   cd pipeline && uv run wingdex-pipeline inspect list
   ```
2. Fill in `as_of` (today's date), `forward_lines` (as many lines as you
   want to project -- not fixed at exactly 4; a null slot is fine for an
   unknown or injured spot), `defense_pairs`, and `goalies.starter`/`backup`
   by playerId. See `data/schema/lines.schema.json` for the exact shape.
3. The site's build fails closed if any id here has no matching
   `data/nhl/players/<id>.json` -- a typo or a stale id from a player who's
   since been traded away is never silently rendered as a blank card.

The repo ships a seed `data/lines.yml` scoped to the 7 real (but trimmed)
players in the pipeline's committed test fixtures -- see the comment at the
top of that file. Replace it with a real projection once you've run the
pipeline live and have the current roster on disk.

## Run the site locally

`site/` is a static Astro site that **only reads files under `data/`** --
it never calls a live API, never writes anything, and has no backend. See
"How the pipeline/site boundary works" below for the contract this relies
on.

```sh
cd site
npm ci          # installs from the committed package-lock.json
npm run dev     # http://localhost:4321, reads ../data by default
```

**Pointing at real vs. sample data.** By default the site reads
`../data` -- whatever the pipeline has actually written to disk locally
(see "Running the pipeline locally" above; run it at least once with
`--source fixtures` or `--source live` first, or `npm run dev`/`build`
will fail closed with a clear "players directory does not exist"
error). To build or test the site with **no pipeline run at all**, point
it at the committed sample dataset instead:

```sh
WINGDEX_DATA_DIR=./sample-data npm run dev    # or: npm run build
```

`site/sample-data/` is a small, committed snapshot generated from the
pipeline's own committed test fixtures (the same 7 real-but-trimmed
players as `pipeline/tests/fixtures/nhl/`) -- regenerate it by running
`uv run wingdex-pipeline run --source fixtures` from `pipeline/` and
copying the output, the same way it was built originally. It exists so a
fresh clone can run `npm ci && WINGDEX_DATA_DIR=./sample-data npm test`
and get a working build with zero Python setup.

**What fails closed, and why.** Every page read is validated against
`data/schema/*.schema.json` with [ajv](https://ajv.js.org/) at build time
(`src/lib/validation/ajv.ts`) -- the exact same schema files the pipeline
validates against before writing, so the two sides of the contract can
never silently disagree. A missing file, a file that fails schema
validation, a player doc whose `schema_version` is older than what the
site supports (`src/lib/schemaVersion.ts`), or a `data/lines.yml`
reference to a playerId with no matching player doc all **throw and fail
the whole build** -- there is no code path that renders a page from
partial or invalid data. See `site/tests/validation.test.ts` and
`site/tests/lines.test.ts`.

**Commands:**

```sh
npm run check    # astro check: TypeScript strict + template typechecking
npm run build    # astro build -> site/dist/
npm test         # build, then the vitest suite, then the external-reference scan
npm run test:unit  # just vitest, without building first (faster local loop)
```

**What's built vs. deferred (Phase 3 scope).** Home page (projected
lines + a headline form chip per player, no analysis), a player page per
player (ranked stats vs. position peers, last-10 trend, season-vs-career,
form tags, style archetype + axis bars), and a players index grouped by
position. **Deferred, not an oversight:**

- **No trend line chart.** `data/nhl/players/<id>.json` carries a single
  rolling-window value and a single season value per stat -- not a
  per-game or per-week series. Building a real line chart would need the
  pipeline to additionally emit a time-indexed array (e.g. one rolling
  value per game date, or a weekly bucket) into the player document, which
  doesn't exist yet. The player page shows the last-10-vs-season-vs-career
  comparison as numbers and text instead.
- **No PWHL/Detroit Clutch, no fights/badges, no GitHub Actions/Pages
  deployment, no search, no chart library, no backend** -- see the
  original Phase 3 brief / `docs/ROADMAP.md`.
- **Percentile tiers ("elite" / "above average" / ...) are a site-only
  convention** (`src/lib/format/percentileTier.ts`), not part of the data
  contract -- mirrors `pipeline/wingdex_pipeline/inspect.py`'s own
  provisional CLI tiers, whose comment explicitly leaves this choice to
  the site. The schema only ever stores the numeric percentile.

## Nightly automation and deployment

The actual GitHub Actions workflow (schedule + Pages deploy) is not yet
implemented -- that's a Phase 4 deliverable, and this section will be
filled in with the real workflow file once it exists. The **contract**
that workflow must follow is decided now, though, because the pipeline
code it will call already has to honor it:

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
- **"Last good data" means the previous commit on the planned `data`
  branch** (see "Provenance and the planned `data` branch" below) --
  once that branch exists, a failed nightly run simply means no new
  commit lands on it, and Pages keeps serving whatever was built from
  the last one that did.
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

## Data and limitations

- **Both APIs are unofficial and undocumented.** The NHL's
  `api-web.nhle.com` / `api.nhle.com` endpoints and the PWHL's
  HockeyTech/LeagueStat feed are not publicly documented products; they
  can change shape or disappear without notice. Everything this pipeline
  assumes about their schemas was verified by calling them live and is
  recorded in `docs/DATA-SOURCES.md` -- that file is the source of truth,
  not this README, for exact endpoints and field names.

- **Small samples are noisy, and this pipeline is built around that.**
  A single game, or even a handful of games, tells you very little about
  a hockey player -- the sport is low-scoring and high-variance. That's
  why ranking thresholds are based on *ice time* (actual exposure to a
  stat's denominator), not games played or appearances:

  - **Skaters** need **150 minutes of total ice time this season** (about
    7-10 games depending on role) before any per-60 rate stat is shown as
    a ranked comparison; below that, the eventual player page will show
    "limited sample" instead of a rank. A flat games-played cutoff was
    rejected because a 4th-line forward and a top-pair defenseman
    accumulate very different ice time in the same number of games --
    using total TOI (the actual denominator of a per-60 rate) treats
    every role fairly instead of penalizing low-minutes players or
    over-trusting high-minutes ones at the same game count.
  - **Goalies** need **250 shots faced this season** before save
    percentage is shown as a ranked comparison. Computed from this
    season's real league data (all 81 NHL goalies, pulled 2026-12-15):
    goalies have faced 27.14 shots per start on average this season, so
    **250 shots-against is roughly equivalent to 9.2 starts**. Shots
    faced, not a start count, because a relief appearance of one period
    faces far fewer shots than a full start, and save percentage's
    actual denominator is shots, not games or starts.

  Both thresholds live in `config/leagues.json` (`min_sample`), not
  hardcoded in Python, so they can be tuned without a code change.

- **What each stat does and does not mean** (see `config/leagues.json`
  for the authoritative, machine-readable version of this, republished
  unchanged to `data/league_capabilities.json` for the site to read):

  - **Points per 60 minutes** includes power-play time. A player who
    gets heavy power-play minutes will look better on this stat than his
    5-on-5 play alone would suggest -- it measures total offensive output
    per minute played, not 5-on-5 skill in isolation.
  - **Shots on goal per 60** is a volume/shot-generation stat, not a
    finishing or skill stat on its own.
  - **Hits per 60 and blocked shots per 60 are two separate
    style/activity indicators, not a quality ranking, and not a combined
    "physicality" number.** They used to be one combined
    `hits_blocks_per_60` stat; split (2026-12-17) because "hits a lot"
    (a physical, engaged forward or d-man) and "blocks a lot" (a
    positional, shot-suppressing d-man) are different roles that a
    combined number blurred together -- see `metrics/style.py`'s
    separate "physical" and "shot-blocking" axes, which read exactly
    these two stats. Neither is a quality ranking: a high rate reflects
    an active role, not necessarily a more effective player, and some
    very good players post low numbers on either because they play a
    low-contact, positionally disciplined game. Two further honesty
    caveats, specific to each:
    - **Hits are recorded by an in-arena scorer**, and scoring
      tendencies vary noticeably from building to building -- fine to
      track for one player over time, less reliable to compare
      precisely across players on different teams (same reasoning as
      the takeaway/giveaway differential below, though hits are still
      shown as a percentile rank, unlike that stat).
    - **Blocked shots partly reflect how much a player's own team
      spends defending**, not just his own willingness to get in front
      of pucks -- a player on a team that's hemmed in a lot will have
      more opportunities to rack up blocks regardless of his individual
      shot-blocking skill. A team effect layered on top of an
      individual one, not purely the latter.
  - **Takeaway-giveaway differential is shown as a raw count, never a
    percentile rank**, and is labeled "scorer-dependent, not comparable
    across arenas." Giveaways and takeaways are recorded by an in-arena
    scorer, and scoring tendencies vary noticeably from building to
    building -- fine to track for one player over time, not reliable to
    rank across players on different teams.
  - **Save percentage is the headline goalie stat; goals-against average
    is secondary context.** GAA depends heavily on the team's defense in
    front of the goalie, not just the goalie's own play -- a goalie
    behind a weak defense can post a worse GAA than their save percentage
    would suggest, and vice versa.

- **How league-wide position peers are sourced, and why call volume stays
  low.** Peers come from exactly three NHL stats-host report types, each
  paginated at a hard 100-rows-per-call cap the API enforces regardless of
  the `limit` requested (see `docs/DATA-SOURCES.md` section 1.5):

  | Report | Gives us | Calls needed (this season) |
  |---|---|---|
  | `skater/summary` | goals/assists/points/shots/faceoff%/TOI-per-game | ~9 (826 skaters) |
  | `skater/realtime` | hits/blocked shots/giveaways/takeaways | ~9 (826 skaters) |
  | `goalie/summary` | wins/losses/save%/GAA/shutouts/TOI | 1 (81 goalies) |

  Skater rows from the first two reports are merged by `playerId` in
  `pipeline/wingdex_pipeline/peers.py`. That's roughly 19 calls per
  pipeline run for the *entire league*, regardless of how many Red Wings
  games are being ingested that night -- deliberately cheap, and it's why
  the peer tables are always fully refreshed rather than incrementally
  updated (season-to-date totals for 826 players change every game
  night; there's no "only the new part changed" shortcut, and at ~19
  calls it doesn't need one).

  One quirk worth knowing if you're reading the peer data directly: NHL's
  `teamAbbrevs` field is a comma-separated string (e.g. `"MTL,DET"`) for a
  player traded mid-season (real example this season: Kirby Dach) --
  the pipeline stores it as-is rather than guessing which team "counts."
  That's a **season-aggregate** quirk specific to the league-wide peer
  table; it does not affect per-game trend data. Every file under
  `data/nhl/det/games/` is scoped to one team (ingestion only ever fetches
  one team's own schedule and boxscores), so every skater row inside it
  is already "that player, as a Detroit player, in that specific game" --
  a rolling trend built by reading every game file for a given player is
  automatically "games with Detroit," with no extra trade-filtering logic
  needed. See `parse_boxscore`'s docstring in `sources/nhl.py` and
  `test_mid_season_trade_does_not_contaminate_per_game_team_scoping` in
  `test_nhl_parsing.py`.

- **Position peers are grouped by position code**, not by role or
  deployment: NHL forwards (`C`/`L`/`R`) are one pool, defense (`D`)
  another, goalies (`G`) their own pool always. This mapping is config,
  not hardcoded -- see `config/leagues.json` `position_groups` per league.

- **A career baseline is not age-adjusted, era-adjusted, or
  role-adjusted.** The "season vs. career baseline" view (see "Player
  metrics" above) compares this season's rate against one flat number
  summed across however many prior seasons a player has -- it does not
  attempt to account for:
  - **Aging.** A career baseline mixes a 22-year-old's rookie numbers
    in with his age-30 numbers, if he's been around that long. A
    younger player who's genuinely still developing will tend to look
    "above his career norm" just from normal growth, not necessarily a
    hot stretch -- and an aging veteran's decline can show up as
    "below his career norm" for the same, unremarkable reason.
  - **Scoring-era drift.** League-wide scoring rates move over time
    (rule changes, era-level shifts in pace and style) independent of
    any individual player getting better or worse. A long career's
    baseline silently blends seasons from different scoring
    environments into one number.
  - **Role changes.** A player moved from a bottom-six to a top-line
    role (or the reverse), or from 5-on-5 minutes to real power-play
    time, will see his rate stats shift for reasons that have nothing
    to do with how well he's playing his current role.

  None of this makes the career view wrong to show -- it's still a
  real, honestly-computed long-run number, with its own sample-size
  floor (see above) so it's never shown from a thin career. It just
  isn't the same claim as "better or worse than he used to play," and
  the site should frame it that way. A shorter window -- comparing
  against, say, just the last 3 seasons instead of the full career --
  would reduce (not eliminate) all three effects, at the cost of a
  smaller, noisier baseline; this is a plausible later variant (see
  `docs/ROADMAP.md`), not built.

## Player metrics

`pipeline/wingdex_pipeline/metrics/` turns the per-game files and peer
tables above into one validated JSON file per player, at
`data/nhl/players/<player_id>.json` (schema:
`data/schema/player_metrics.schema.json`). This is the data a future
player page (Phase 3) will read; nothing here renders anything yet.

A few statistical ideas show up for the first time in this stage. Each
is explained here in plain language once; the code comments where
they're implemented point back to this section rather than repeating
the explanation.

- **Per-60 rate.** "Points per 60 minutes" isn't a player's actual
  scoring pace -- it's a way to compare players who get very different
  amounts of ice time on a level footing. A player who scores 1 point in
  10 minutes and one who scores 6 points in 60 minutes have the *same*
  rate (6 per 60), even though their raw totals look wildly different.
  **Rule that matters for correctness:** a rate over several games is
  always `sum(the stat across all those games) / sum(ice time across
  those same games) * 60`, computed once over the whole window --
  **never** the average of each game's own individually-computed rate.
  Averaging per-game rates would let a 3-minute shift with a lucky bounce
  swing the result exactly as much as a full 20-minute game, which is
  backwards: a low-TOI game is where a per-60 number is noisiest, so it
  should count for *less* of the total, not an equal share. This is
  implemented once, in `metrics/rates.py`'s `ratio_of_sums`, and reused
  for both the rolling window and the season-with-this-team baseline
  described below. `pipeline/tests/test_rates.py` has a test built
  specifically to fail if this is ever "simplified" into an average by
  mistake.

- **Percentile rank.** A percentile says *where* a player sits among his
  position peers this season, as a share: the 70th percentile means his
  season value is at or above about 70% of qualifying peers at that
  stat. It says nothing about the *size* of the gap -- a tightly bunched
  stat can produce big percentile swings from tiny real differences, and
  vice versa. Ties get equal credit (the standard "mean rank" rule: a
  tied value is treated as sitting at the middle of its tie group) so
  two players with the identical number never get arbitrarily ranked
  above or below each other -- see `metrics/percentiles.py`.

  **Direction matters, and it isn't automatic.** `metrics/percentiles.py`'s
  `percentile_rank` always answers "what share of the pool is at or below
  this value" -- correct as-is for a higher-is-better stat (more
  points/60 is better, so a higher raw value should get a higher
  percentile), but exactly backwards for a lower-is-better one like GAA
  (fewer goals against is better, so the *lowest* GAA in the pool should
  get the *highest* percentile). This was a real bug caught in the
  owner's Phase 2b review: a goalie with a well-below-average 3.40 GAA
  (league GAA for qualified goalies that season ran roughly 1.7-4.9,
  median ~2.94) was showing at the 81.9th percentile, as if a high GAA
  were a good thing. Every `stat_definition` in `config/leagues.json`
  now declares `higher_is_better` explicitly (`true` for points/shots/
  hits+blocks/save_pct, `false` for GAA), and `metrics/player_metrics.py`
  flips the percentile for a lower-is-better stat before it's written
  out: `100 - percentile_rank(value, pool)`. That flip is exact, not
  approximate -- for a pool of size n, "share of peers with a strictly
  worse (higher) value, plus half of any tied" is identically `100 -
  percentile_rank(value, pool)`, which falls straight out of the
  mean-rank formula (`count(x>v) = n - count(x<v) - count(x==v)`). Every
  player document also carries the stat's own `higher_is_better` flag,
  so a consumer never has to re-derive it, but **`percentile` itself is
  always oriented the same way regardless** -- higher percentile is
  always better, for every stat, once it's in the player document.

- **Minimum sample / "limited sample" status.** A player below the
  Phase 1 ice-time (skaters) or shots-against (goalies) threshold never
  gets a numeric rank for a rankable stat -- the player document reports
  `"status": "limited_sample"` with `percentile: null` instead. A handful
  of games is too small a sample to say anything reliable about where a
  player really stands; showing a precise-looking percentile from 20
  minutes of ice time would be a false sense of confidence; refusing to
  rank it and saying so plainly is the honest alternative.

- **Rolling trend and the noise threshold.** The "trend" on each stat
  compares a rolling last-10-games value against the player's
  season-with-this-team value (both computed via ratio-of-sums, as
  above). A small sample bounces around by chance alone -- a real
  player's last 10 games will drift above and below his season number
  even if nothing about how he's playing has actually changed, the same
  way 10 coin flips don't always come out 5-5 even with a fair coin.
  Reporting every such bounce as "trending up" or "trending down" would
  be reporting noise as if it were signal.

  To avoid that, a direction is only assigned when the rolling-vs-season
  gap clears **2.0 standard errors of the rolling window's own sampling
  noise** (`NOISE_THRESHOLD_SE_MULTIPLIER = 2.0` in `metrics/trend.py`).
  This replaced an earlier version (caught in the owner's Phase 2
  review) that sized the threshold off of half a *between-player*
  standard deviation -- how much players typically differ *from each
  other* this season. That answers a different question than "did this
  player's own number move more than a 10-game sample of his own games
  would wobble by chance," and the review's label-stability check (next
  paragraph) showed it in practice: a league where everyone happens to
  be bunched together produced a threshold so tight it flagged noise as
  a trend constantly, regardless of how volatile the rolling window
  actually was.

  The replacement estimates each stat's *own* sampling noise directly
  from its underlying event counts, using the standard small-sample
  tools for that:
  - **Counting stats** (points, shots, hits+blocks, goals against) are
    modeled as **Poisson** -- the standard model for "how many times did
    a comparatively rare, roughly independent event happen in a fixed
    span." A Poisson count's variance is just the count itself, so the
    standard error of a `count / exposure` rate is `sqrt(count) /
    exposure`. A flat zero events across 10 games doesn't mean the true
    rate is exactly zero, just that there isn't enough data to tell --
    so rather than let a zero count collapse the threshold to a
    meaningless zero width, a standard continuity correction treats zero
    observed events as carrying as much uncertainty as half an event
    would (`POISSON_CONTINUITY_CORRECTION = 0.5`).
  - **Save percentage** is modeled as **binomial** instead -- a
    hit-or-miss rate, not a count of rare events. Its standard error is
    `sqrt(p*(1-p)/n)`. The same small-sample problem shows up (a shutout
    or a leaky stretch would otherwise produce a zero-width threshold),
    fixed with the standard Agresti-Coull adjustment: compute `p` and
    `n` as if two extra saves and two extra goals against had happened
    (`AGRESTI_COULL_PSEUDO_SUCCESSES = 2`).
  - Only the rolling window's own noise is modeled, not the season
    baseline's -- a deliberate simplification justified by the season
    value almost always coming from more games than the window (see
    "not enough games yet," next).

  **The multiplier was chosen by simulation, and revised once in the
  owner's Phase 2b review after the first simulation turned out to
  measure the wrong question.** The original simulation re-evaluated a
  simulated stable player's label after every game across a season: the
  old between-player threshold flipped the label on about **29% of
  those re-evaluations**; a within-player threshold at 1.5 standard
  errors cut that to about **4%**. That's a real number, but it measures
  something gentler than it sounds -- consecutive 10-game windows share
  9 of their 10 games, so they're highly correlated and rarely cross a
  threshold boundary from one night to the next *no matter how loose the
  threshold is*. It answers "how often does this label flicker night to
  night," not "how often would a single trend check, looked at in
  isolation, be wrong" -- which is the question that actually matters
  for trusting a label the first time you see it. Measured directly (by
  Monte Carlo, independent single-window draws at realistic event
  counts, not a correlated season sequence), that single-check
  false-positive rate at 1.5 standard errors is actually **~13-17%**,
  not ~4% -- roughly 1-in-7, because +/-1.5 SE only brackets ~87% of a
  stable distribution under a normal approximation. Given this project's
  "never present a noisy number as a verdict" principle,
  `NOISE_THRESHOLD_SE_MULTIPLIER` was raised to **2.0**, bringing the
  single-check false-positive rate down to a more conventional **~4-7%**
  -- at a real, accepted cost in detection power: a genuine, sustained
  +50% rate increase over a 10-game window, for a stat with a realistic
  event count, is caught well under half the time. Hockey counting
  stats over 10 games are genuinely noisy; this threshold is
  deliberately conservative about calling that noise a "trend," not a
  promise it will catch every real hot or cold stretch quickly.
  `pipeline/tests/test_label_stability.py` locks a smaller, deterministic
  version of the season-flip check into the test suite. Like the
  constant it replaced, this is a judgment call, not a law of
  statistics -- written down here, in the code, and nowhere else.

  **"Too few events to call a trend."** The same simulation showed that
  below a certain event count, the test has essentially no power at
  all -- even a wildly unrealistic +80% spike is barely ever detected,
  and the false-positive rate itself becomes erratic (Poisson's
  discreteness at tiny counts, compounded by the noise estimate being
  computed from the same tiny count it's judging). Reporting "no clear
  change" in that regime would be dishonest: it reads as "checked, no real change"
  when the truth is "not enough signal to say anything." Below
  `POISSON_MIN_EVENTS_FOR_TREND_POWER` (6) raw events in the rolling
  window for a counting stat, or `BINOMIAL_MIN_TRIALS_FOR_TREND_POWER`
  (60) shots faced for save percentage, `trend.status` is
  `"insufficient_power"` (`direction_label: "too few events to call a
  trend"`) instead of ever computing a direction. This shows up most
  often for `points_per_60` on lower-ice-time players -- exactly the
  case the review called out -- and rarely for the other stats, which
  accumulate much larger counts over a 10-game window.

  The label wording depends on the stat's category, not the stat itself
  (`metrics/trend.py`'s `DIRECTION_LABELS`, driven by `category` in
  `config/leagues.json`): production and goaltending stats get
  "trending up/down," hits+blocks (an activity stat, not a quality one)
  gets "more/less active" instead -- never "better" or "worse." The
  takeaway-giveaway differential's category (`puck_management`) is
  deliberately absent from that table, so it **never** gets a direction
  label at all (`trend.status: "not_applicable"`), on top of never
  getting a percentile rank -- it stays a plain raw-count differential,
  exactly as described above.

- **"Not enough games yet" is its own trend status, not a quiet
  "no clear change."** A rolling window with fewer than 10 games -- a
  recent call-up, a return from injury, or (the real case in the
  fixtures) a player freshly traded in with 1 game for this team --
  isn't a "last 10 games" sample at all. An earlier version of this code
  computed a direction from however many games were available, which
  meant a single game with no change from itself would silently report
  "no clear change" -- a precise-looking label from essentially no data,
  which is exactly
  the kind of false confidence this project avoids elsewhere (see
  "limited sample" above). Every stat's `trend` object now carries a
  `status` field -- `"ok"` (a direction was evaluated), `"insufficient_games"`
  (fewer than `ROLLING_WINDOW_GAMES` games; `direction` is `null` and
  `direction_label` plainly says `"not enough games yet"`),
  `"insufficient_power"` (enough games, but too few underlying events --
  or, for save_pct, shots faced -- for the noise estimate to have any
  real ability to tell a change from chance; `direction_label` says
  `"too few events to call a trend"`; see "the noise threshold" above),
  `"no_data"` (enough games, but the rate or noise estimate still
  couldn't be computed), or `"not_applicable"` (this category never
  gets a trend, e.g. puck_management). Only `"ok"` ever carries a real
  up/down/no_clear_change direction.

- **Season vs. career baseline -- a second comparison, alongside the
  rolling trend, never instead of it.** Every rankable stat also
  carries a `career` object: where this season's own rate sits relative
  to the player's **ratio-of-sums rate across every prior completed
  regular season** (never the one in progress), computed once per
  player in `metrics/career.py` and stored at
  `data/nhl/career/<player_id>.json` (schema:
  `data/schema/career_baseline.schema.json`). This answers a different
  question than the rolling trend: "is this season unusual for *him*,
  over his whole career" rather than "has he moved recently relative to
  his own season so far."

  **Minimum career sample, so a thin history never gets compared.**
  Skaters need **both** 82+ prior games **and** 60,000+ seconds (1,000+
  minutes) of prior ice time; goalies need **1,000+ prior shots
  against** (the actual denominator of save percentage, same reasoning
  as the single-season minimum-sample rule above). Below that, the
  career view reports `"not_enough_career_data"` instead of a
  comparison. A player with literally zero prior regular-season rows
  (a true rookie) gets a distinct `"no_prior_seasons"` status -- "never
  played before" is a more certain fact than "played, but not enough of
  a sample yet," and the two are worth telling apart.

  **Both sides' noise are combined, unlike the rolling trend.** The
  rolling-vs-season comparison above deliberately ignores the season
  baseline's own sampling noise, because the season is normally *much*
  bigger than a 10-game window. That simplification doesn't hold here:
  the *current* season (the smaller side of this comparison) can itself
  be a fairly thin sample relative to a whole career, so this comparison
  computes a Poisson/binomial standard error for **both** sides and
  combines them as `sqrt(season_se**2 + career_se**2)` -- the standard
  formula for the standard error of a difference between two independent
  estimates. A direction is only assigned when the gap clears `2.0`
  combined standard errors, the same `NOISE_THRESHOLD_SE_MULTIPLIER`
  the rolling trend uses. Both sides also get their own
  "enough raw events to have any power" check (the same
  `POISSON_MIN_EVENTS_FOR_TREND_POWER`/`BINOMIAL_MIN_TRIALS_FOR_TREND_POWER`
  floors as the rolling trend) -- clearing the games/TOI/shots-against
  minimums above guarantees enough *games*, but a long, quiet career can
  still have very few actual events of a specific kind (a real-world
  example: a physical, low-event-rate forward can rack up 200+ career
  games with single-digit career points), so `"insufficient_power"` can
  still apply even to an otherwise-qualifying career. When this happens,
  a `"reason"` field says which side was too thin: `"season_thin"` (the
  common case -- a short or recent-call-up season, e.g. Kirby Dach's
  real 1-game-with-Detroit sample), `"career_thin"` (the low-event-rate
  veteran case above), or `"both"`.

  **Immutable only *within* a season, not forever.** A completed prior
  season's own totals never change, but *which* seasons count as
  "prior" does -- once the in-progress season finishes, it becomes a
  prior season and every baseline that excluded it is stale. Career
  files are therefore keyed by the season they were built "as of":
  `data/nhl/career/<as_of_season>/<player_id>.json`. At season
  rollover, the new season simply has no directory yet, so
  `ensure_career_baselines` rebuilds every player from scratch under
  it rather than reusing last season's numbers; the old season's
  directory is left on disk (gitignored, regenerable, never deleted by
  the pipeline) rather than cleaned up automatically.

  **A career baseline can also be `"career_baseline_unavailable"` --
  distinct from both the statuses above.** This is a *run-level*
  operational state, not a fact about the player's career: his career
  may well be long enough to qualify, but this run's live fetch for him
  failed (see "Career baseline fetches are non-blocking" above) and he
  has no existing baseline from an earlier run to fall back on. It's
  deliberately a different claim from `"not_enough_career_data"` (we
  successfully fetched, and his career really is short) and from the
  generic `"no_data"` -- a reader should be told "we couldn't check this
  tonight," not something that reads like a fact about the player
  himself.

  **Labels describe the number, not a verdict, same as the rolling
  trend** -- "above/below his career norm" for production and
  goaltending stats, "more/less active than his career norm" for hits
  per 60 and blocked shots per 60, "in line with his career norm" when
  the gap doesn't clear the threshold. These are deliberately different
  wording from the
  rolling trend's "trending up/down" (a recent-trajectory phrase that
  would be the wrong framing for "where does this season sit versus his
  whole career"), defined separately in `metrics/career.py`'s
  `CAREER_DIRECTION_LABELS`. `puck_management` (the takeaway/giveaway
  differential) is absent from that table too, for the same reason it's
  absent from the rolling trend's labels.

  **Known limitations** (see "Data and limitations" below for the full
  writeup): a career-long baseline mixes together however much a
  player has aged, how NHL scoring rates have drifted over a long
  career, and any role changes along the way -- it is not a
  age-adjusted or era-adjusted number.

- **Form tags ("On fire" / "Ice cold") -- TWO independent evaluators per
  rankable stat, computed in `metrics/form.py`.** A form tag is a
  stronger, narrower claim than either comparison this document already
  makes: percentile alone isn't enough (a player can rank near the top
  while sitting exactly where he always does), and a noise-cleared move
  alone isn't enough (a real move off a low base is still a
  below-average player). Both evaluators require BOTH a percentile bar
  AND a noise-cleared directional gap from a baseline -- they just use
  different baselines, and **never read each other's result**:
  - **`last10` scope**: his last-10 rolling value ranks at/above the
    80th percentile (hot) or at/below the 20th (cold) of his position
    pool (`FORM_HOT_PERCENTILE_THRESHOLD`/`FORM_COLD_PERCENTILE_THRESHOLD`),
    AND the rolling trend above already cleared its own noise threshold
    in that same direction against his OWN SEASON rate (reuses
    `trend.direction` exactly, never recomputed). A minimum window ice
    time (`MIN_FORM_WINDOW_TOI_SECONDS`, 6000s/100 min) applies on top
    of the trend's own gates.
  - **`season` scope**: his season percentile ranks at/above 80 or
    at/below 20, AND the career comparison above already cleared its
    own combined-noise threshold in that same direction against his OWN
    CAREER baseline (reuses `career.direction` exactly). The sample
    floor is the player's existing season min-sample gate
    (`meets_min_sample` -- proposed rather than inventing a new number:
    if he isn't even season-ranked, he shouldn't get a season form tag
    either). **Never shown without a usable career baseline** -- if the
    career comparison's own status is `no_prior_seasons`,
    `not_enough_career_data`, `career_baseline_unavailable`, or
    `insufficient_power`, the season form status passes that exact
    reason through rather than collapsing it into a generic "no tag."
    Concretely: a star sitting at the 99th percentile but exactly in
    line with his own career norm gets **no** season tag -- percentile
    alone was never enough.

  Because the two scopes are genuinely independent, a player can be
  `"on_fire"` this season (a career year) while `"ice_cold"` the last 10
  games (a recent cold stretch off that career year), or the reverse --
  both are real, honest, simultaneously-true claims, not a contradiction
  to resolve. Each stat's `form` object is now `{"last10": {...},
  "season": {...}}`, each with its own `status`/`tag`/`label`. The
  display text names the scope (`config/labels.json`), **locked as
  proposed**: **"On fire (last 10)"** / **"Ice cold (last 10)"** vs.
  **"Hot season"** / **"Cold season"**.

  **Headline form (locked as proposed, one tag per player per scope,
  not just per stat).** For a home-page badge or similar, a single
  player-level tag is more useful than scrolling every stat's own form
  -- `headline_form` at the top of the document is literally a copy of
  whichever stat is this role's designated headline stat's own `form`
  field (never a separate computation): `points_per_60` for a skater,
  `save_pct` for a goalie (both now flagged `"headline": true` in
  `config/leagues.json` -- `points_per_60` wasn't before this change).
  Because it's just a copy with no indication of which stat it's about,
  `headline_form` also carries `stat_key` and a tooltip-style
  `stat_label` resolved from `config/labels.json`'s new `headline`
  section -- **"Scoring form"** for a skater's `points_per_60`-based
  badge, **"Save percentage form"** for a goalie's `save_pct`-based one
  -- so a UI showing just the badge can still say what it's a badge of.

  **Known simplification (last10 only), same one `style` makes:** the
  last-10 rolling value is ranked against the SEASON-long position
  pool, because no separate "last-10 league-wide" pool exists (no other
  team's last-10 window is in this pipeline's data).

- **Style archetypes -- what KIND of game a skater plays, never how
  good he is at it, computed in `metrics/style.py`.** Nine
  plain-language archetypes, in priority order (first match wins).
  **Locked 2026-12-17** after the real-data check below, with ONE
  explicit exception called out where it applies:
  1. `offensive_menace` -- `offense` (points_per_60 percentile) >=
     `STYLE_HIGH_PERCENTILE_THRESHOLD` (70).
  2. `defense_first` -- `blocks` (blocked_shots_per_60 percentile) >= 70.
  3. `just_punching_things` -- `hits` (hits_per_60 percentile) >= 70.
  4. `offensive_black_hole` -- `shots` (shots_per_60 percentile) >= 70
     AND `offense` <= `STYLE_UNDER_THE_RADAR_CEILING` (40) -- shoots a
     lot, it isn't translating into points.
  5. `offensive_minded` -- `offense` >=
     `STYLE_MODERATE_PERCENTILE_THRESHOLD` (55) -- leans offensive
     without clearing the full "menace" bar.
  6. Low-activity branch -- `offense`, `shots`, `hits`, AND `blocks` all
     <= 40:
     - `defensive_black_hole` (**last10 only**) -- regular ice time
       (`toi_percentile` >= `REGULAR_TOI_PERCENTILE_FLOOR`, 40) AND his
       on-ice goal differential relative to his own teammates over the
       identical games (`relative_plus_minus_per_60`) is at/below
       `DEFENSIVE_BLACK_HOLE_RELATIVE_PLUS_MINUS_CEILING` (-1.0 goals/60
       -- **PROVISIONAL, the one constant in this whole rule that is
       NOT locked**; see the real-data check below for why). The SAME
       quiet profile with a neutral/positive relative +/- is
       `cardio_merchant` instead -- a milder read, not a black hole.
     - `cardio_merchant` -- regular ice time, otherwise (always this one
       at `season` scope -- there's no season-scope black hole check).
     - `under_the_radar` -- NOT regular ice time (a limited/part-time
       role, not just a quiet one).
  7. `balanced_presence` -- everything else.

  `offense`/`shots`/`hits`/`blocks` are four separate percentiles now
  (changed from three, where `offense` used to average points and
  shots together) -- splitting them out is what makes
  `offensive_black_hole` visible at all: a high-shots/low-points player
  used to get averaged into an unremarkable middling "offense" number.
  All four read stats that are already first-class ranked stats
  elsewhere in the document. **`relative_plus_minus_per_60`** (last10
  only, always `null` at season scope) is this player's own plus/minus
  per 60 over his rolling window, minus his teammates' (every other DET
  skater who played in the identical games, pooled by ratio-of-sums,
  excluding the player himself) plus/minus per 60 over that same exact
  set of games -- comparing against teammates over the SAME games
  controls for how the team as a whole did over that stretch. It is a
  raw rate (goals/60), not a percentile -- there's no natural pool for a
  team-relative number. **Plus/minus itself is known to reflect
  goaltending, teammates, and matchups, not just this player** -- see
  `config/labels.json`'s `defensive_black_hole`/`cardio_merchant`
  descriptions, which say this explicitly. `toi_percentile` (this
  player's TOI-per-game, ranked against his position's TOI-per-game
  distribution) decides `cardio_merchant`/`defensive_black_hole` vs.
  `under_the_radar` but isn't itself one of the four axis bars.
  `"Defense first"` is the one label for a shot-blocking-heavy profile
  (a near-synonym "Defensive minded" was considered and rejected, to
  avoid two labels for the same thing). **`"Defensive pylon"`** (a
  genuinely weak defensive player, not just a quiet one) is **not
  implemented** -- it needs on-ice/shift data this pipeline doesn't
  have; see `docs/ROADMAP.md`.

  **Two separate reads, not one: `season` and `last10`**, same reasoning
  as form above.

  **Real-data check the lock-in decision was based on.** The committed
  fixtures only have 5 skaters -- nowhere near enough -- so this was
  checked against one real live pull (within an owner-given 60-call
  budget): the full real league-wide skater peer table (828 skaters)
  and all 33 of DET's real finished games this season. Season-scope,
  across the REAL league-wide pool (the statistically meaningful number
  -- 547 qualifying forwards, 281 defense): every archetype stayed
  comfortably under the ~40% target (`offensive_menace` highest at
  23-25%; `under_the_radar`/`cardio_merchant` each under 2.5%). On the
  strength of that, **`STYLE_HIGH_PERCENTILE_THRESHOLD` (70),
  `STYLE_UNDER_THE_RADAR_CEILING` (40), `STYLE_MODERATE_PERCENTILE_THRESHOLD`
  (55), and `REGULAR_TOI_PERCENTILE_FLOOR` (40) are locked** (owner
  decision, 2026-12-17). `defensive_black_hole` did fire on real data (a
  real DET forward hit it in 2 of his 24 real last-10 windows this
  season), so the mechanism isn't dead on arrival, but DET alone is too
  small a sample (1 team, 27 skaters) to calibrate
  `DEFENSIVE_BLACK_HOLE_RELATIVE_PLUS_MINUS_CEILING` with confidence --
  **that one constant stays explicitly PROVISIONAL, not locked, pending
  a check against other teams' real data before public launch; no
  further live pulls are planned until then.** A real game-by-game
  flicker check (sliding the last-10 window across each DET regular's
  actual 20-33 game log) found a 20.2% overall flip rate across 17 real
  players/332 real transitions, ranging from 0% (a few players whose
  profile never left one bucket all season) to ~44-50% for players who
  sit near a threshold most of the time -- the same "flickers more near
  an edge" pattern any threshold read has, not a sign of a broken rule
  on its own.

  **Goalies never get a style read** -- these axes are skater-specific
  by construction (`not_applicable` for both windows).

  Every player document's top-level `style` object carries `season` and
  `last10`, each with `status`, `archetype`, `label`, `axes`
  (`offense`/`shots`/`hits`/`blocks`, each a percentile or `null`),
  `toi_percentile`, and `relative_plus_minus_per_60`.

- **Form/style display text lives in `config/labels.json`, not in
  Python, on purpose.** Unlike the rolling trend's and career
  baseline's up/down wording (hardcoded in `metrics/trend.py`/
  `metrics/career.py` -- a stable, small vocabulary that's part of the
  statistical design), form tags and style archetypes are closer to a
  product/copy decision -- their wording should be tunable without
  touching classification logic. `config/labels.json` is hand-maintained
  (same pattern as `config/leagues.json`), validated against
  `data/schema/labels.schema.json`, and republished verbatim to
  `data/labels.json` by `wingdex-pipeline run`. `metrics/form.py` and
  `metrics/style.py` never read it themselves -- they return a plain
  tag/archetype key (and, for form, a scope), and
  `metrics/player_metrics.py` resolves the display text via
  `labels_config.py` before writing it into the player document (the
  same place `config/leagues.json`'s per-stat `label`/`caveat` text
  already gets embedded). `headline_form`'s `stat_label` tooltip is
  resolved the same way, from `config/labels.json`'s separate
  `headline` section (keyed by stat_key rather than tag/archetype) --
  see "Headline form" above. **These labels describe activity, style, and
  on-ice results relative to teammates only, never defensive quality or
  overall player quality** -- see each description in
  `config/labels.json` for the exact wording (including, for the two
  black-hole archetypes, an explicit note that plus/minus reflects
  factors outside a player's control), and the hits/blocked-shots
  caveats above for why a high rate isn't automatically "good."

- **Regression to the mean, informally.** This is *why* small-sample
  numbers bounce around and shouldn't be over-read: an unusually hot or
  cold short stretch is disproportionately likely to include some good
  or bad luck mixed in with real play, and luck doesn't persist --
  so the next stretch tends to land closer to a player's true underlying
  level than the hot/cold stretch did. It's not a force pulling players
  back to average; it's a consequence of variance being real. The
  "limited sample" status and the noise-threshold trend labels above are
  both, in effect, ways of not over-reacting to this.

- **Two different "seasons," on purpose.** A traded player (the real
  example this season is Kirby Dach, MTL -> DET) has a full-season,
  all-teams total in the league-wide peer table, and a Detroit-only
  subset of games in this team's own per-game files. **Ranking** uses
  the full-season all-team total, matching how the league itself
  aggregates him. **Rolling trend and its season baseline** use only
  this team's games, because that's all the per-game files for this team
  ever contain (see "How league-wide position peers are sourced" above)
  -- mixing the two would silently compare numbers from two different
  scopes. Every player document carries `"multi_team_season": true/false`
  so the site can show a "with Detroit" note on the trend chart rather
  than inferring it from a team-name string.

- **Forwards are one combined position pool in v1.** Centers, left
  wings, and right wings are ranked together as a single `forward` pool
  (`config/leagues.json`'s `position_groups`), not split into separate
  C/LW/RW pools. This is a known v1 simplification, not an oversight --
  splitting further would shrink each pool's sample size and is
  deferred; see `docs/ROADMAP.md`.

- **Output.** One file per player at `data/nhl/players/<player_id>.json`
  (not one combined blob), each validated against
  `data/schema/player_metrics.schema.json` with `additionalProperties:
  false`, matching the strict-schema convention from Phase 1. Career
  baselines are a second, separate output at
  `data/nhl/career/<as_of_season>/<player_id>.json` (schema:
  `data/schema/career_baseline.schema.json`) -- written **once per
  player per season**, and never rewritten while that season is the
  one in progress, because a prior, already-completed season's totals
  don't change. A player who already has a career file *for the
  current season* is never refetched on a later run (see
  `metrics/career.ensure_career_baselines`); only a player's first-ever
  game with this team, a true rookie's first-ever NHL game, the season
  itself rolling over, or a `schema_version` bump (an existing file
  from before a breaking shape change, e.g. the hits/blocked-shots
  split -- see `wingdex_pipeline/schema_version.py` -- is treated
  exactly like a missing file) costs a fetch.

## Exploring the data locally

There's no server for this -- see "Nightly automation and deployment"
and `docs/ROADMAP.md`: this project runs for $0 and stays static, and a
local HTTP API isn't needed to look at some JSON files. For now there
are two ways to poke at what the pipeline writes to `data/`:

### 1. The `inspect` CLI subcommands

`wingdex-pipeline inspect` reads whatever's already in `data/<league>/`
(run `wingdex-pipeline run` first -- see "Running the pipeline locally")
and prints plain-text tables, readable without knowing what a percentile
or a standard error is. Nothing here writes anything or touches the
network.

```sh
cd pipeline
uv run wingdex-pipeline inspect list                     # every player: position, GP, sample-size flag
uv run wingdex-pipeline inspect player "Dach"             # name (partial match) or numeric player_id
uv run wingdex-pipeline inspect player 8481523
uv run wingdex-pipeline inspect compare "Raymond" "Copp"   # must be the same position group
```

`inspect player` shows each stat's season value, percentile (with a
plain-language tier -- "elite," "above average," etc., a CLI-only
convenience, not part of the data contract), **both** comparison views
(a "Last 10" column for the rolling trend, a "Career" column for the
season-vs-career-baseline view), and any caveats; it also surfaces the
"not enough games yet" / "limited sample" / "traded this season" /
"no prior NHL seasons" / "not enough career data yet" notes described
above rather than hiding them. `inspect compare` refuses to compare
players in
different position groups (a forward vs. a goalie isn't a fair
comparison -- they're not even ranked against the same pool) and prints
a clear error instead of a misleading table.

Add `--json` to any of the three for the raw data instead of a table
(the full validated player document for `player`/`compare`, or a slim
per-player summary list for `list`) -- useful for piping into `jq` or
another script. Run against the committed fixtures by default
(`uv run wingdex-pipeline run --source fixtures` first); run against
real data with `--source live` first instead.

These are read-only and intentionally thin -- see
`pipeline/wingdex_pipeline/inspect.py` and `pipeline/tests/test_inspect.py`.
**If a local server for this is ever added later, it must bind to
127.0.0.1 only and be read-only** -- not planned right now; the Astro dev
server (`cd site && npm run dev`, see "Run the site locally" above) is
the actual local frontend.

### 2. DuckDB and `jq` directly on the files

The derived data is just JSON on disk, so you don't need the CLI at
all. [DuckDB](https://duckdb.org) can query JSON files (including
globs of many files) directly with no import step; its CLI isn't a
pipeline dependency (nothing in `pipeline/pyproject.toml` requires it),
just a handy tool to have around for ad hoc questions -- install it
separately (`brew install duckdb` or see duckdb.org) if you want it.

Top qualified forwards by points per 60, from the per-player metrics
files (`data/nhl/players/*.json`):

```sql
-- run via: duckdb (then paste), or: duckdb -c "<query>"
WITH players AS (SELECT * FROM read_json_auto('data/nhl/players/*.json'))
SELECT name, team, s.season_value AS points_per_60, s.percentile
FROM players, UNNEST(stats) AS t(s)
WHERE position_group = 'forward'
  AND s.key = 'points_per_60'
  AND s.status = 'ranked'
ORDER BY points_per_60 DESC;
```

Raw per-game boxscore totals, straight from the ingested game files
(`data/nhl/det/games/*.json`) -- no derived stats involved, just
reading what was actually recorded:

```sql
SELECT sk.name, SUM(sk.shots_on_goal) AS shots, SUM(sk.toi_seconds) / 60.0 AS minutes
FROM read_json_auto('data/nhl/det/games/*.json') g, UNNEST(g.skaters) AS t(sk)
GROUP BY sk.name
ORDER BY shots DESC;
```

For a single player file, plain `jq` is often faster than firing up
DuckDB:

```sh
jq '{name, team, multi_team_season}' data/nhl/players/8481523.json
jq '.stats[] | {label, season_value, percentile, trend: .trend.direction_label}' \
  data/nhl/players/8481523.json
```

## Provenance and the planned `data` branch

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

This exists because the plan (Phase 4) is to publish generated per-game
data and peer tables to a dedicated `data` branch rather than committing
them to `main`/`develop` -- each file needs to stand on its own there,
traceable without relying on this branch's commit history. **On this
branch, none of that generated output is committed** -- `data/nhl/` and
`data/league_capabilities.json` are gitignored (see `.gitignore`); only
`data/schema/` (the contract) and `config/leagues.json` (hand-maintained)
are. Running the pipeline locally still writes real files to `data/nhl/`
on disk -- they just won't show up in `git status` as something to commit.

## Repo layout

```
wingdex/
  config/
    leagues.json              # hand-maintained: per-league capabilities + stat menu (COMMITTED)
    labels.json               # hand-maintained: form tag / style archetype display text (COMMITTED)
  data/
    schema/                   # JSON Schema files -- the pipeline/site contract (COMMITTED)
    lines.yml                 # hand-maintained: tonight's projected lines, by playerId (COMMITTED -- see "Editing data/lines.yml")
    league_capabilities.json  # published copy of config/leagues.json (gitignored -- regenerate locally)
    labels.json               # published copy of config/labels.json (gitignored -- regenerate locally; read by the site)
    nhl/
      det/games/<game_id>.json       # one file per finished DET game (gitignored -- regenerate locally)
      peers/skaters-<season>.json    # league-wide skater peer table (gitignored -- regenerate locally)
      peers/goalies-<season>.json    # league-wide goalie peer table (gitignored -- regenerate locally)
      players/<player_id>.json       # one file per player: season rank + rolling trend + form tag + career comparison + style archetype (gitignored -- regenerate locally)
      career/<as_of_season>/<player_id>.json  # one file per player per season: ratio-of-sums baseline across prior seasons (gitignored -- regenerate locally; immutable within a season, rebuilt at rollover or on a schema_version bump)
  docs/
    DATA-SOURCES.md           # observed API schemas, endpoints, quirks -- source of truth
    ROADMAP.md                # deferred work, and the $0/static/secret-free constraint it must fit
  pipeline/                   # Python: the only thing that writes to data/
    wingdex_pipeline/
      cli.py                   # `wingdex-pipeline run|inspect|canary ...` -- see "Running the pipeline" / "Exploring the data locally"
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
        player_metrics.py        # orchestration: builds + writes one file per player
    tests/
      fixtures/nhl/             # small, real, trimmed API response subsets (COMMITTED)
      test_label_stability.py  # simulated label-flip-rate regression check for metrics/trend.py
      test_career.py            # metrics/career.py: baseline building, status gates, non-blocking fetch design
      test_form.py               # metrics/form.py: percentile + trend-direction gating, tag thresholds
      test_style.py              # metrics/style.py: archetype rule cascade, season/last10 status gating
      test_inspect.py           # `inspect.py`'s formatting/lookup logic
      test_contract_canary.py   # contract_canary.py: fixture-shape checks + live-canary plumbing
      test_nhl_query_builder.py # golden test: query builder matches the confirmed-working request
      test_*.py                 # 356 tests, no network
  .cache/                      # gitignored; local-only raw API responses for debugging
  site/                        # TypeScript: Astro, static site build -- the only thing that READS data/
    sample-data/                # committed snapshot of fixture-based output (COMMITTED) -- see "Run the site locally"
    src/
      lib/
        data/                    # loadPlayers.ts / loadLabels.ts / loadLines.ts -- validate-then-cache loaders
        validation/              # ajv wrapper + DataContractError (every failure fails the whole build)
        format/                  # pure text/tier helpers (trend/career/form/style/percentile) -- unit tested
      types/                     # TS types mirroring data/schema/*.schema.json
      pages/                     # index.astro (home), players/index.astro, players/[id].astro
      components/                # Layout, Footer, PlayerCard, StatRow, StyleBars, FormChip
    scripts/check-external-refs.mjs  # the external-resource build-output scan (also a vitest-imported module)
    tests/                       # vitest: validation, lines cross-refs, career/trend/form status text, the scan
```

### How the pipeline/site boundary works

The pipeline is the only thing that writes under `data/`. Every file it
writes is validated against a schema in `data/schema/` before being
written; the site validates against the exact same schema files when it
reads them (`site/src/lib/validation/ajv.ts`), so a pipeline bug and a
site bug are caught by the same contract instead of silently disagreeing
with each other -- see "Run the site locally" above for what fails
closed. The site never reads `config/` directly -- anything it needs
from `config/leagues.json` (stat labels, categories, caveats) is
republished to `data/league_capabilities.json` by the pipeline first (the
site doesn't currently read this file at all -- every stat's label/
caveat/category is already embedded per-player in
`data/nhl/players/<id>.json`), and the same goes for `config/labels.json`
(the longer "why this label" text for form tags and style archetypes,
which the player doc deliberately only carries a short label for) via
`data/labels.json`, which the site DOES read. `data/lines.yml` is the one
piece of site-facing data the pipeline never touches at all -- it's
hand-maintained, same spirit as `config/`, just scoped to the site.
This contract is unaffected by what's committed to this branch's git
history (see "Provenance and the planned `data` branch" above) -- it's
about what's on disk under `data/` when the site builds, whether that
came from a local pipeline run or a checkout of the `data` branch.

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
