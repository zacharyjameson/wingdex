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

> **Status:** Phase 1 (pipeline) and Phase 2 (per-player metrics) are
> done. The site (Phase 3) and nightly automation (Phase 4) don't exist
> yet -- this README documents what's built so far and says clearly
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
   an honest "limited sample" status) per stat, plus a rolling
   last-10-games-vs-season trend with a plain up/down/steady label. See
   "Player metrics" below.

What it does *not* do yet (by design, not oversight):
- No site (Phase 3).
- No nightly GitHub Actions schedule (Phase 4).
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

Node.js/Astro prerequisites will be added here once Phase 3 (the site)
exists.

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
uv run pytest        # 184 tests, all offline, no network ever
uv run ruff check .  # lint
```

Tests never hit the network -- they read the same committed fixtures
described above. If the NHL changes a response shape, the fix is: re-probe
the live API, update `docs/DATA-SOURCES.md`, regenerate the fixtures from
the new real response, then update the parsing code until tests pass
again. Never hand-edit a fixture to make a test pass without a real
response behind it.

## Editing `data/lines.yml`

Not yet implemented -- this is a Phase 3 deliverable (the home page's
hand-maintained "projected lines of the night"). This section will be
filled in when that file exists.

## Nightly automation and deployment

Not yet implemented -- this is a Phase 4 deliverable (GitHub Actions
schedule + Pages deploy). This section will be filled in when that
workflow exists.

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
  - **Hits + blocked shots per 60 is a style/activity indicator, not a
    quality ranking.** A high rate reflects a physical, engaged role, not
    necessarily a more effective player -- some very good players post low
    numbers here because they play a positional, low-contact game. The
    eventual player page will label this as "activity," never as "good."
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
  gap clears **1.5 standard errors of the rolling window's own sampling
  noise** (`NOISE_THRESHOLD_SE_MULTIPLIER = 1.5` in `metrics/trend.py`).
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

  **1.5 was chosen by simulation**, not guessed: for a player whose true
  rate never changes, the old between-player threshold flagged a
  noise-only wiggle as a trend on about **29% of nightly
  re-evaluations**; the new within-player threshold at 1.5 standard
  errors cuts that to about **4%**, while a stricter 2.0 multiplier
  pushed it down to ~1% at the cost of almost never catching an actual,
  large, sustained rate change either. `pipeline/tests/test_label_stability.py`
  locks a smaller, deterministic version of this same check into the
  test suite. Like the constant it replaced, 1.5 is a judgment call, not
  a law of statistics -- written down here, in the code, and nowhere
  else.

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
  "steady."** A rolling window with fewer than 10 games -- a recent
  call-up, a return from injury, or (the real case in the fixtures) a
  player freshly traded in with 1 game for this team -- isn't a "last 10
  games" sample at all. An earlier version of this code computed a
  direction from however many games were available, which meant a
  single game with no change from itself would silently report "steady"
  -- a precise-looking label from essentially no data, which is exactly
  the kind of false confidence this project avoids elsewhere (see
  "limited sample" above). Every stat's `trend` object now carries a
  `status` field -- `"ok"` (a direction was evaluated), `"insufficient_games"`
  (fewer than `ROLLING_WINDOW_GAMES` games; `direction` is `null` and
  `direction_label` plainly says `"not enough games yet"`), `"no_data"`
  (enough games, but the rate or noise estimate still couldn't be
  computed), or `"not_applicable"` (this category never gets a trend,
  e.g. puck_management). Only `"ok"` ever carries a real up/down/steady
  direction.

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
  false`, matching the strict-schema convention from Phase 1.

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
convenience, not part of the data contract), trend status/direction,
and any caveats; it also surfaces the "not enough games yet" /
"limited sample" / "traded this season" notes described above rather
than hiding them. `inspect compare` refuses to compare players in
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
127.0.0.1 only and be read-only** -- not planned right now; Phase 3's
Astro dev server will be the actual local frontend once the site exists.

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
  data/
    schema/                   # JSON Schema files -- the pipeline/site contract (COMMITTED)
    league_capabilities.json  # published copy of config/leagues.json (gitignored -- regenerate locally)
    nhl/
      det/games/<game_id>.json       # one file per finished DET game (gitignored -- regenerate locally)
      peers/skaters-<season>.json    # league-wide skater peer table (gitignored -- regenerate locally)
      peers/goalies-<season>.json    # league-wide goalie peer table (gitignored -- regenerate locally)
      players/<player_id>.json       # one file per player: season rank + rolling trend (gitignored -- regenerate locally)
  docs/
    DATA-SOURCES.md           # observed API schemas, endpoints, quirks -- source of truth
    ROADMAP.md                # deferred work, and the $0/static/secret-free constraint it must fit
  pipeline/                   # Python: the only thing that writes to data/
    wingdex_pipeline/
      cli.py                   # `wingdex-pipeline run|inspect ...` -- see "Running the pipeline" / "Exploring the data locally"
      inspect.py                # read-only local data exploration (no network, no writes) -- used by `inspect` subcommands
      http.py                  # rate-limited, polite HTTP client
      io_paths.py               # single place defining where files live under data/
      league_config.py          # loads/validates config/leagues.json, publishes it
      models.py                 # typed records + TOI parsing + per-60 math
      schema_validate.py        # jsonschema wrapper used by every writer
      ingest.py                 # per-game ingestion (idempotent)
      peers.py                  # league-wide peer table build (always refreshed)
      sources/nhl.py            # NHL API client (live + fixture-backed) + parsing
      metrics/
        rates.py                 # ratio-of-sums rate math (season-with-team + rolling window)
        percentiles.py           # mean-rank percentile within a qualifying position pool
        trend.py                 # rolling-vs-season noise threshold (within-player SE) + category-based wording
        player_metrics.py        # orchestration: builds + writes one file per player
    tests/
      fixtures/nhl/             # small, real, trimmed API response subsets (COMMITTED)
      test_label_stability.py  # simulated label-flip-rate regression check for metrics/trend.py
      test_inspect.py           # `inspect.py`'s formatting/lookup logic
      test_*.py                 # 184 tests, no network
  .cache/                      # gitignored; local-only raw API responses for debugging
```

The site (`site/`, Astro) doesn't exist yet -- Phase 3.

### How the pipeline/site boundary works

The pipeline is the only thing that writes under `data/`. Every file it
writes is validated against a schema in `data/schema/` before being
written; the site (once it exists) will validate against the exact same
schema files when it reads them, so a pipeline bug and a site bug would
both be caught by the same contract instead of silently disagreeing with
each other. The site never reads `config/` directly -- anything it needs
from `config/leagues.json` (stat labels, categories, caveats) is
republished to `data/league_capabilities.json` by the pipeline first.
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
