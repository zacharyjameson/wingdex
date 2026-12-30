# Player metrics, home page, and data limitations

Moved out of the main README (2026-12-18) to keep that file short --
see README.md "Links" for the pointer back here. Nothing in this file
was rewritten in the move; headings and content are exactly what they
were in the README.

## Home page: team overview

**Replaces the removed hand-maintained `data/lines.yml` "projected lines"
page (owner-approved 2026-12-17).** The projected-lines idea is deferred,
not abandoned -- see `docs/ROADMAP.md`. The home page is now a fully
pipeline-computed **team overview**: season leaderboards and form-tag
highlights, with **no stat logic in the site** -- every number the home
page shows arrives from `data/nhl/<team>/team_summary.json` already
sorted, floored, and formatted-ready.

`metrics/team_summary.py` builds this from data the pipeline already has:

- **Leaders** (top 5 each): points, goals, assists (season totals), ice
  time (average per game), hits (total, shown with per-game alongside),
  and save percentage (goalies). Read straight from the league-wide peer
  tables, filtered to this team's current roster (every `player_id` with
  an already-written player doc).
- **Minimum games floor (skaters only).** Skater leader lists require
  `config/leagues.json`'s `team_summary.min_games_played_for_leaders`
  (currently 10, matching the rolling-window size) so a one- or two-game
  call-up can't top a leaderboard on a tiny sample.
- **Goalie save-percentage list has no floor (schema v13, early-read
  task, 2026-12-22).** Every goalie who has appeared at all shows --
  save %, GP, shots faced, and GAA, sorted by raw save % -- with a small
  confidence badge ("Early read (2 GP)", etc., see "Early-read
  percentiles via statistical shrinkage" below) standing in for the
  250-shots floor this list used to enforce. A 1-game backup goalie
  shutting the door for a period is real information a fan watching that
  game already has; hiding it from the home page just because the
  season-long rate isn't trustworthy *yet* was throwing away a thing the
  page could say honestly (show the number, label it clearly as early)
  instead of not at all. The 250-shots-faced threshold still exists and
  still matters -- it's now the **established tier** boundary for a
  goalie's own percentile rank, not a home-page visibility gate.
- **Form highlights** (heating up / cooling off / standout season vs.
  career / down year vs. career): read straight from each player doc's
  already-computed `headline_form` -- **no new tag, no new threshold**.
  "Heating up" is exactly `headline_form.last10.tag == on_fire`; the
  other three lists are the analogous (last10/ice_cold),
  (season/on_fire), (season/ice_cold) reads. Ordered within a list by the
  headline stat's own season percentile (an existing number, not a new
  composite score) -- strongest read first.
- **Active point streaks** (top 5, floored at
  `config/leagues.json`'s `streak_form.show_streak_min_games`): name,
  position, current point-streak length, and its G/A/P breakdown --
  see "Point streaks" under "Player metrics" below for the full
  writeup (what counts as a streak, the streak-based "On fire" rule,
  and the real-data threshold calibration).
- **Explicit empty states, never omission.** Every leader list and every
  form list is present even when empty (e.g. right now, with only one
  real game ever ingested into this dev dataset, every form list is
  genuinely empty) -- the site renders "No one is flagged right now"
  rather than hiding the section or showing filler.

This is computed automatically as part of `wingdex-pipeline run` (no
separate command) and validated against
`data/schema/team_summary.schema.json` the same way every other derived
document is.


## Team record: standings, team vitals, recent/upcoming games (pipeline, 2026-12-30; site, team-home-page task, 2026-12-30)

`metrics/team_record.py` builds `data/<league>/<team>/team_record.json`
(schema: `data/schema/team_record.schema.json`), read by the site's new
team home page at "/" and "/clutch/" (`site/src/components/pages/
TeamHomePage.astro`, via `lib/data/loadTeamRecord.ts`) -- see
CLAUDE.md's Open items for that page's own writeup. It covers three
things, all already computed and validated against real data:

- **Standings.** This team's own full record (wins/losses/OT losses,
  points, points%, goal differential, home/away splits, current
  streak, last-10 record) plus its rank. "Points%" is the share of
  every point available so far that a team has actually earned --
  `points / (games_played * max_points_per_game)` -- the standard way
  hockey compares teams that have played a different number of games
  (an OT/shootout result is still worth at least one point, unlike a
  plain regulation loss, so plain win fraction would understate a team
  that's lost a lot of close games in extra time). `max_points_per_game`
  is **2 for the NHL** (2-1-0: a win earns 2, an OT/shootout loss earns
  1, a regulation loss earns 0) and **3 for the PWHL** (3-2-1-0,
  confirmed from the league's own published rulebook text -- see the
  PWHL points system note below); the two percentages are NOT
  comparable across leagues. For the NHL,
  the `standings_table` shown is scoped to this team's own **division**
  (8 teams) -- the real site layout calls for a compact division table,
  not all 32 teams -- while `rank.league`/`rank.conference`/
  `rank.wildcard` still give the WIDER context ("28th of 32 in the
  league", "14th of 16 in the Eastern Conference", "8th of 10 in the
  wildcard race"). For the PWHL, `standings_table` is the full 12-team
  league (no division table needed at that size).
- **Team vitals** (NHL only -- see "Data and limitations" below):
  goals-for/against per game, power play %, penalty kill %, shots-for/
  against per game, shooting %, save %, and faceoff %, each shown with
  this team's own rank ("5th of 32") among every team the league's own
  stats report covers. **Rank** here just means "where does this
  number sit compared to every other team's same number, best first"
  -- for a stat where LOWER is better (goals-against per game, shots-
  against per game), "best" means smallest, not largest; this is
  tracked per-stat in config, not assumed.
- **Recent results and upcoming games.** This team's own last 10
  finished games (opponent, home/away, final score, W/L/OTL) and next
  5 scheduled games -- built entirely from data the pipeline already
  fetches for other reasons (the season schedule for NHL, the same
  league-wide `scorebar` feed standings are derived from for PWHL), at
  zero additional live calls beyond what standings/vitals themselves
  need.

**PWHL points system and record format (points-rule bug fix,
2026-12-30).** The PWHL does NOT use the NHL's 2-1-0 points -- its own
published rulebook text specifies **3-2-1-0**: a regulation win earns
3 points, an overtime-or-shootout win earns 2, an overtime-or-shootout
loss earns 1, a regulation loss earns 0. Every PWHL record on the site
shows the league's own four-number format, **RW-OTW-OTL-RL**
(regulation wins, overtime-or-shootout wins, overtime-or-shootout
losses, regulation losses), with an `(i)` legend explaining it --
deliberately NOT the NHL's three-number W-L-OTL shape, since the two
leagues' points systems aren't the same and showing PWHL in NHL's
format would silently misstate its real standings. Each team's record
is derived per-game, not from any cumulative snapshot: `sources/
pwhl.py`'s `pwhl_game_finish_type` reads the scorebar feed's own
`GameStatusStringLong` field for each of a team's finished games
(`"Final"` = regulation, `"Final SO"` = shootout, `"Final <N> OT"` =
overtime) and credits the right result type; a game whose finish type
can't be determined is **excluded** from every team's record (never
guessed at) and listed in a top-level `excluded_games` field with its
own reason. League/conference rank follows the PWHL's real tiebreak
order -- points, then points % (fewer games played), then regulation
wins, then regulation-plus-overtime wins with shootout wins
specifically excluded from that last criterion -- and when two teams
are genuinely tied on every one of those, both share the same rank and
carry a `tie_note` rather than being arbitrarily broken.

**Data and limitations:**

- **PWHL has no team-level rate stats at all, honestly flagged, not
  faked.** No PWHL endpoint was found (after 3 reasonable probes) that
  reports PP%/PK%/shots-for-against/faceoff% at the team level --
  `team_vitals.available` is `false` for PWHL, with a plain-language
  `unavailable_reason` string, and the team page (once built) is
  expected to show an honest "not available for the PWHL yet" card
  rather than an empty or fabricated grid. See
  `docs/DATA-SOURCES.md` 2.17.
- **PWHL standings have no dedicated endpoint either** -- derived
  instead from the same `scorebar` feed that already supplies
  schedules, which happens to carry every team's current record on
  every row. One real, documented simplification this carries: the
  feed's per-team running loss totals don't say WHICH specific losses
  were OT/shootout losses, only the cumulative count, so this
  pipeline makes a defensible but not independently-verified choice
  (mark the most recent `N` losses as OT losses, where `N` is the
  team's own real current OT-loss total) for that team's own last-10/
  streak read; the separate per-game "recent results" list does not
  apply this correction at all and always shows a loss as plain `L`,
  which is itself documented as a simplification in code
  (`sources/pwhl.py`'s `build_pwhl_recent_results`).
- **NHL standings/team-stats reconcile with each other for real.**
  Cross-checked during this task: Detroit's `goalFor`/`gamesPlayed`
  matched exactly between `standings/now` and `team/summary` (112/40
  both ways, real 2026-27 data as of 2026-12-30).
- **No "should"/causal language anywhere in this data.** A team's rank
  or vitals describe what already happened this season, not why, and
  never predict what happens next -- see the project's standing rule
  against predictions/playoff odds.

This is computed automatically as part of `wingdex-pipeline run` for
both leagues (2 extra live calls/run for NHL -- `standings/now` +
`team/summary`; 1 extra live call/run for PWHL -- `scorebar`) and
validated against `data/schema/team_record.schema.json`. A fail-closed
completeness check (`completeness.py`'s `check_team_record_completeness`,
live runs only) confirms the full league standings this run saw really
does cover every team `config/leagues.json`'s `league_team_count` says
the league has, and that this team's own reported games-played matches
the number of game files actually on disk.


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
    percentage is shown at the **established** confidence tier.
    Computed from this season's real league data (all 81 NHL goalies,
    pulled 2026-12-15): goalies have faced 27.14 shots per start on
    average this season, so **250 shots-against is roughly equivalent to
    9.2 starts**. Shots faced, not a start count, because a relief
    appearance of one period faces far fewer shots than a full start,
    and save percentage's actual denominator is shots, not games or
    starts. Below 250 shots, a goalie now gets an **early-read**
    percentile (built from statistical shrinkage, not a raw rate) rather
    than no percentile at all -- see "Early-read percentiles via
    statistical shrinkage" below.

  Both thresholds live in `config/leagues.json` (`min_sample`), not
  hardcoded in Python, so they can be tuned without a code change. (As
  of schema v13, they're also the **established**-tier boundary for the
  confidence-tier system described below -- the same two numbers, one
  new meaning layered on top.)

- **Per-game headline, per-60 detail (owner-approved 2026-12-17).** Every
  skater's four rate stats (points, shots, hits, blocked shots) now have
  BOTH a per-game version and a per-60 version, each a fully separate,
  independently-ranked `stat_definitions` entry in
  `config/leagues.json` -- same ratio-of-sums and Poisson-noise machinery
  as every other rate stat, just with GAMES as the exposure instead of
  TOI seconds (`metrics/rates.py`'s `game_count` denominator field). The
  player page shows the **per-game number as the headline row** ("what he
  actually produces per game dressed" -- the plain, eye-test-friendly
  number) with the **per-60 number as a labeled secondary line**
  ("Adjusted for ice time: X per 60 minutes (Nth percentile)") directly
  underneath, including the power-play-time caveat. Each row's rank,
  trend, form, and career comparison come from **that row's own
  computation** -- the per-game and per-60 versions of the same raw stat
  are never the same number twice, and a UI never shows one's status
  borrowed from the other's.

  Two deliberate reuse decisions, so this addition didn't quietly retune
  anything already validated against real data:
  - The four new per-game stats reuse the **existing** TOI-based
    `skater_toi_seconds` qualification floor (150 minutes), not a new
    games-played floor -- see `config/leagues.json`'s
    `_min_sample_reuse_note`. The TOI floor already implies roughly
    7-10 games; introducing a second, separate games-played floor just
    for the per-game stats would let a player qualify for one flavor of
    a stat but not its paired counterpart, which would be confusing for
    no real benefit.
  - **Style labels, form tags, headline-form logic, and their
    thresholds are computed off the per-60 stats only, unchanged.** The
    80th/20th percentile form-tag bar, the `FORM_HOT_PERCENTILE_THRESHOLD`
    constants, `points_per_60` as the skater headline stat -- none of
    that was retuned or re-pointed at a per-game number. Those thresholds
    were validated against real league-wide data before this change
    (see `config/labels.json`'s "LOCKED 2026-12-17" comment) and adding a
    per-game display option is a presentation change, not a reason to
    reopen a validated statistical decision. The four new per-game stats
    still get their own full `form`/`career` treatment (required by the
    same generic per-stat machinery every stat gets), but nothing reads
    them for a style archetype or the player-level headline badge.

- **"Last 10 games" always means the player's own last games, with the
  window shown explicitly (owner-approved 2026-12-17).** The rolling
  window (`metrics/player_metrics.py`'s `own_games[-ROLLING_WINDOW_GAMES:]`)
  was already, and remains, THIS PLAYER's own last up to 10 games with
  this team, sorted chronologically -- never the team's last 10 calendar
  games, which could include games he missed (scratch, injury, call-up).
  What changed: every player doc now carries a top-level `last10_window`
  (`games_count`, `start_date`, `end_date`, `is_full_window`), and the
  player page states it explicitly ("1 game in window, Dec 12, 2026 --
  not yet a full 10-game look") rather than leaving a reader to guess
  whether "last 10" really means 10. This was prompted by an investigation
  into why Lucas Raymond's last-10 window looked thin: the real,
  committed dev dataset (`pipeline/tests/fixtures/nhl/`) has only ever
  ingested **one** real DET regular-season boxscore (the other two
  schedule rows in that fixture are preseason games, correctly excluded
  by `list_finished_games`'s `gameType == 2` filter) -- so every player's
  rolling window in this dataset genuinely has 1 game in it, honestly
  reported, not a bug. A real nightly run against the live API across a
  full season would accumulate a true 10-game window the same way; this
  fixture set is intentionally tiny for fast, offline, deterministic
  tests.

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

- **Schema migrations for career baselines, not a forced refetch
  (added 2026-12-17).** `data/nhl/career/<season>/<player_id>.json`
  files are expensive to refetch (one NHL career-history call per
  skater's two report types, per goalie's one) and that endpoint has a
  confirmed history of breaking independently of the league-wide peer
  endpoint (`docs/DATA-SOURCES.md` 1.9.3). Rather than bump
  `schema_version` and force every career file to be refetched on the
  next live run -- which would fail outright while that endpoint is
  broken -- `pipeline/wingdex_pipeline/migrations.py` walks a career
  file forward one version at a time through a chain of pure,
  in-memory "bridge" functions (`BRIDGES: dict[int, Callable]`, one
  entry per version step), each one either deriving any new field from
  data the file already has (e.g. the four new per-game baseline
  fields are pure arithmetic on the existing `numerator_sum` /
  `prior_games` already stored -- no raw per-season rows needed) or
  doing pure bookkeeping (a version bump with no shape change). A file
  with no further bridge available reports `needs_refetch` instead of
  silently guessing. Run it explicitly, separately from `run`:

  ```sh
  uv run wingdex-pipeline migrate-career-baselines --season 20262027 --dry-run   # report only
  uv run wingdex-pipeline migrate-career-baselines --season 20262027             # write
  ```

  Every migrated file is validated against the current
  `career_baseline.schema.json` before being written -- a migration
  that would produce an invalid document fails loudly instead of
  writing it. Confirmed 2026-12-17 against the 7 real career files that
  existed: all were one version-step bridge away (`migrate_any_role_baseline_v5_to_v6`,
  pure bookkeeping, no new fields needed), migrated with **zero live
  calls**, before this session's `data_source` field addition would
  otherwise have required them to look stale. Before running any
  migration against real data, back up `data/nhl/career/` to somewhere
  outside the repo first -- this tooling is tested, but "the one
  season of expensive-to-refetch data" is exactly the thing not to
  find out the hard way isn't recoverable.

- **A completeness invariant that fails the run closed, not open
  (added 2026-12-17).** Two checks, both in
  `pipeline/wingdex_pipeline/completeness.py`:
  - `check_schedule_completeness` -- after ingesting games, the set of
    finished-regular-season game IDs the schedule reports must exactly
    match the set of game files actually on disk under
    `data/<league>/<team>/games/`. A missing or an orphaned-extra game
    ID raises `CompletenessError` naming it directly, rather than
    silently publishing a season that's quietly missing a game.
  - `check_player_games_reconciliation` -- for every player appearing
    in our own per-game files, "games played" counted our own way
    (TOI > 0 in a game we ingested) must equal "games played" as the
    league-wide peer table reports it for that player. The one
    documented exception: a player traded mid-season
    (`multi_team_season: true`, detected from a comma in the peer
    table's `team` field) is allowed to have *fewer* games with us
    than his season total (he played some of them elsewhere) -- but
    never *more*, which would still be an impossible, loudly-reported
    state. Any other mismatch raises `CompletenessError` naming the
    player.

  **Both checks are gated by `--source`, not always-on**:
  `cli.py`'s `run()` only enables them for `--source live`
  (`check_completeness=True`). The committed dev fixtures
  (`pipeline/tests/fixtures/nhl/`) deliberately pair a single ingested
  game with a full real season of peer-table totals -- a real,
  documented, by-design asymmetry (see "Last 10 games" above) that
  these invariants would otherwise correctly, but uselessly, reject
  every time the offline test suite runs. The invariant exists to
  catch a genuinely incomplete *live* pull, not to validate that a
  deliberately tiny test fixture looks like a full season. Both are
  tested in `pipeline/tests/test_completeness.py`, including a
  deliberately-missing game and a deliberately-mismatched player.
  **Confirmed clean against the real live 2026-27 season, 2026-12-17:**
  both checks passed on the first real `--source live` run with no
  exceptions invoked.

- **A `data_source` field on every player and team-summary document,
  and a "SAMPLE DATA" site banner driven by it (added 2026-12-17).**
  Every `data/<league>/players/<id>.json` and
  `data/<league>/<team>/team_summary.json` document now carries a
  top-level `data_source: "live" | "fixtures"`, written verbatim from
  the CLI's own `--source` flag at generation time -- never inferred
  or guessed downstream. The site reads this field directly: whenever
  any page's data has `data_source: "fixtures"`, that page renders a
  visible banner (`site/src/components/SampleDataBanner.astro`, text
  from `config/labels.json`'s `sample_data_banner`) reading "SAMPLE
  DATA, not real stats." This matters because `site/sample-data/` (the
  tiny, offline, committed fallback dataset used for the deployed demo
  build) is fixtures-derived and will otherwise look indistinguishable
  from a real nightly pull to a visitor. Confirmed both ways by
  building against both datasets and checking `dist/`: the banner
  renders on every page (home, players index, player page) when built
  from `site/sample-data`, and is absent on all three when built from
  a real `--source live` pull.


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

- **Minimum sample and confidence tiers.** A player's exposure (ice
  time for a skater, shots faced for a goalie) to a stat determines one
  of four **confidence tiers**, computed once per player per scope
  (`metrics/confidence.py`'s `classify_confidence_tier`) and reused for
  every rankable stat and for style:

  - **`established`** -- at or above the existing Phase 1 threshold
    (150 min TOI for a skater, 250 shots faced for a goalie). Shown
    exactly as before this feature existed: the player's own raw season
    rate, ranked against the position pool's raw rates.
  - **`settling`** -- at least half the established threshold, but
    below it.
  - **`early_read`** -- above a small floor (see below) but below half
    the established threshold.
  - **`insufficient`** -- below even that floor (a single shift, a
    mop-up relief appearance). No percentile at all, same as the old
    flat `limited_sample` status.

  `settling` and `early_read` are new: a player in either tier now gets
  a real percentile, built from a **shrunk estimate** instead of his
  raw rate, rather than nothing. See the next section for what that
  means and why it's still honest.

- **Early-read percentiles via statistical shrinkage (schema v13,
  2026-12-22).** The problem with ranking a player on 2 games of data:
  his raw rate is almost pure noise. A player who scores on his first
  shift isn't actually a 164-point-pace player; he got a bounce. The
  textbook fix for "a raw rate measured on too little data" is
  **shrinkage** -- also called **regression to the mean**: blend the
  player's own small sample with a sensible prior (here, the position
  pool's established-tier average) in proportion to how much evidence
  each side has. A player with almost no ice time ends up looking
  almost exactly like "an average player at his position," because
  that's the most honest guess available; as his own sample grows, the
  blend leans more and more on what he's actually done, until past the
  established threshold it's just his raw rate again -- no blending at
  all.

  The formula (`metrics/shrinkage.py`'s `shrink_rate`), in the same
  units as the stat itself:

  ```
  shrunk = (observed_events + prior_rate * k) / (exposure + k)
  ```

  `k` is the prior's weight, expressed in the stat's own denominator
  units (ice time, games, or shots) -- think of it as "how many minutes/
  games/shots of *fake* average play the prior is worth." A small `k`
  lets a player's own results dominate almost immediately; a large `k`
  keeps him anchored near the position average until he's accumulated a
  lot of real evidence. **Chosen per-stat** (`config/leagues.json`'s
  `shrinkage_k`/`shrinkage_k_unit` on each `stat_definition`) so a noisy
  counting stat shrinks harder than a stable one:

  | Stat (NHL) | `k` | unit | why |
  |---|---|---|---|
  | `points_per_60` | 120 | TOI minutes | goals/primary points are rare, bursty events -- shrink hard |
  | `points_per_game` | 6 | games | same event, game-denominated |
  | `shots_per_60` | 20 | TOI minutes | a shot attempt is common and fairly stable shift to shift |
  | `shots_per_game` | 3 | games | |
  | `hits_per_60` | 40 | TOI minutes | more scorer/style-dependent than shots, shrink a bit harder |
  | `hits_per_game` | 4 | games | |
  | `blocked_shots_per_60` | 50 | TOI minutes | noisiest of the four activity stats -- depends heavily on team shot-share that game |
  | `blocked_shots_per_game` | 5 | games | |
  | `save_pct` | 150 | shots faced | a goalie's shot-level outcome is close to a coin flip early -- shrink hard, same order of magnitude as the 250-shot established threshold |
  | `gaa` | 90 | TOI minutes | derived from the same saves/shots process as save_pct, shrunk on the same logic |

  PWHL adds two per-game-only counting stats with their own `k`:
  `goals_per_game` (8 games) and `assists_per_game` (6 games) -- a goal
  is rarer and bouncier than a point (which includes assists), so it
  gets a slightly larger `k` than `points_per_game`.

  **These numbers are a first cut, not owner-locked** -- picked by
  reasoning about relative event rarity/noisiness, not fit against real
  variance data (that would need a season's worth of game logs to do
  properly, out of scope for this pass). `config/leagues.json`'s
  `early_read` block says so explicitly in its own `_comment`. Treat
  them the same way as `defensive_black_hole`'s -1.0 ceiling in
  `config/labels.json` -- reasonable defaults to revisit once there's
  real data to check them against.

  **The early-read floor and peer pool.** Below `early_read.min_exposure`
  (300 seconds / 5 minutes of TOI for a skater, 5 shots faced for a
  goalie, both in `config/leagues.json`) a player gets no percentile at
  all -- a single shift is excluded not because the *math* would fail
  (shrinkage is well-defined even at zero exposure -- it just returns
  the prior rate exactly), but because a result that's 100% "we have no
  idea, here's the average" isn't worth presenting as "his" number. The
  **early-read peer pool** a shrunk value is ranked against is built the
  same way: every peer clearing that same small floor, each peer's own
  value *also shrunk* -- comparing one early-season player to a pool of
  honestly-labeled early-season peers, not to the full established pool
  computed a different way. `settling_exposure_fraction` (0.5) sets the
  `early_read` / `settling` boundary at half the established threshold;
  all three numbers are in the same `early_read` config block, with the
  same "not yet owner-locked" caveat.

  **What never changes:** the prior is always the *established* pool's
  mean (never a shrunk one, to avoid the prior itself drifting as more
  early-read players get added), `toi_per_game` is never shrunk (it's a
  simple average with no "events" to blend, so it stays the plain
  established-pool comparison at every tier), and -- most importantly --
  **noise gates on *change* claims are untouched.** A last-10-games
  trend, a form tag (`on_fire`/`ice_cold`/etc.), and point streaks still
  require their existing minimum event counts and still say "too few
  events to call a trend" when underpowered. Shrinkage answers "where
  does he stand right now" (a *descriptive* question, where "here's our
  best guess, clearly labeled as a guess" is better than silence); it
  does not touch "has he changed" (a *comparative* question, where a
  confident-sounding wrong answer is worse than admitting the data can't
  support one yet).

  **Style archetypes** (`metrics/style.py`) use the exact same
  shrunk percentiles against the exact same locked thresholds (70/40/
  55/40 and the provisional `defensive_black_hole` -1.0 rule) -- not
  retuned for early reads. A style label can now appear from game 1,
  always carrying its own confidence badge and, until `established`, a
  "provisional -- may change as more games are played" note. A player
  with literally zero TOI/shots still gets `confidence_tier:
  "insufficient"` and no style label at all -- shrinkage needs *some*
  exposure to blend with; it isn't a way to invent a read from nothing.

  **Confidence tiers in the data.** Every player document carries a new
  top-level `confidence` block (`{season: {tier, games_played},
  last10_style: {tier, games_played}}`), and every `stats[]` entry and
  both `style.season`/`style.last10` entries carry their own
  `confidence_tier`. The site shows a small badge ("Early read (2 GP)",
  "Settling (6 GP)") next to any percentile or style label that isn't
  `established`, and renders that percentile's bar with a lighter,
  hatched fill so a shrunk estimate is never visually mistaken for a
  full-sample one. See `lib/format/confidenceTier.ts` and
  `config/labels.json`'s `confidence` block for the exact text.

- **Confidence tiers scaled to season length (tier-scaling task,
  2026-12-23, PWHL).** The 150-minute/250-shot "established" boundary
  above is really an NHL-sized number, tuned for an 82-game season --
  reused verbatim for the Clutch's 30-game season, it would take most
  of a PWHL skater's whole season just to reach "established" even
  while playing every game. `config/leagues.json` now carries each
  league's own `games_per_season` (82 / 30), and every SEASON-exposure
  "established" boundary is scaled by that ratio (≈0.366):

  | Config key | NHL | PWHL before | PWHL now |
  |---|---|---|---|
  | `min_sample.skater_toi_seconds` | 9000s (150 min) | 9000s (150 min) | **3300s (55 min)** |
  | `min_sample.goalie_shots_against` | 250 shots | 250 shots | **90 shots** |
  | `line_effectiveness.min_shared_toi_minutes` | 20 min | 5 min | **7 min** |
  | `line_effectiveness.established_shared_toi_minutes` | 60 min | 15 min | **22 min** |

  **What does NOT scale, on purpose:** the `early_read.min_exposure`
  floor (a flat "avoid garbage from a single shift" bar, not tied to
  season length), the last-10-games window/form thresholds (CLAUDE.md
  already locked these as deliberately unscaled -- PWHL's smaller
  3-game window is meant to honestly show `limited_sample`/
  `insufficient_power` rather than have its bar lowered to match), and
  shrinkage's own `k`/`shrinkage_k_minutes` (a *statistical* unit --
  "how many minutes of fake average play the prior is worth" -- which
  has nothing to do with how long a season is).

  **A new absolute floor, so "established" still means something.**
  Minutes/shots alone can't catch a trio that cleared
  `established_shared_toi_minutes` on quiet, low-event ice time --
  `line_effectiveness.established_min_shared_attempts` (NHL 80, PWHL
  40, both PROPOSED) downgrades an otherwise-`established` trio to
  `settling` when its combined shot-attempt count doesn't clear it.
  Checked against real data before being chosen: the one real NHL trio
  currently `established` has 207 combined attempts (well clear of 80);
  the one real PWHL trio currently `established` has 53 (clear of 40).

  **Where real Clutch data landed, before vs. after** (3 real games on
  file): the real skater Cayla Barnes moved from `early_read` to
  `settling` against the committed test fixture (the real, full
  dataset now shows her `established` -- a different, larger real
  sample, not a contradiction); the real goalie Andrea Brändli is
  `settling`. Of the 20 real skaters on file, the new thresholds show
  established (6), settling (6), early_read (6), and insufficient (1,
  one game played) -- under the OLD NHL-sized thresholds, essentially
  nobody would ever reach `established` in a 30-game season no matter
  how many games they played, which was the whole problem this task
  fixed. The real line-effectiveness trios: the season's most-
  effective trio (Knight-Watts-Compher) is `established` (53 combined
  attempts, clears the new 40-attempt floor); the least-effective trio
  (Darkangelo-Shiga-O'Brien) is `early_read` (9.5 shared minutes, below
  the new 7-22 minute early_read/settling range's midpoint).

  **One short note, Clutch pages only.** Rather than repeating "PWHL's
  season is short" next to every tier badge, Clutch pages (home,
  players index, and every player page) show a single `(i)` note next
  to the page title explaining tiers are scaled to the 30-game season
  -- NHL pages are unchanged, and nothing else on the site mentions it.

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

- **Point streaks -- a plain count, not a rate, computed in
  `metrics/streaks.py`.** A point streak is simply how many *consecutive
  games a skater appeared in* with at least one point. "Appeared in"
  matters: a game he didn't dress for (healthy scratch, injury,
  call-up gap) neither extends nor breaks the streak -- it's just
  invisible to it, the same way `trend.py`'s rolling window already
  only ever looks at games he actually played. Unlike every other
  number on this page, a streak carries **no noise gating, no
  percentile, no minimum-sample floor** -- it's a fact anyone could
  verify by counting box scores by hand, so there's nothing to gate.
  Three facts, computed over the player's full season (not just the
  last-10 window above):
  - **Current point streak**: games, and the goals/assists/points
    totals and start date over that run. Zero (not missing) if his most
    recent game had no point.
  - **Longest point streak this season**: the single longest such run
    anywhere in the season so far -- may or may not be the current one.
  - **Current pointless streak**: the mirror image, shown only when
    nonzero. Exactly one of the current point/pointless streaks is ever
    nonzero at a time.

  Goalies get `streaks.status: "not_applicable"` -- a point streak
  isn't a meaningful goalie concept.

  **Streak-based "On fire," alongside the rate-based test above, never
  replacing it.** `config/leagues.json`'s per-league `streak_form` block
  (`show_streak_min_games`, `on_fire_min_streak_games`,
  `require_multipoint_game_in_streak`) adds a second, independent way to
  earn the `last10`-scope "On fire" tag: a current point streak at or
  above `on_fire_min_streak_games` games (with, for a league that
  requires it, at least one multi-point game somewhere in that streak).
  The two tests are combined with OR -- either one alone is enough --
  and each `form` entry now carries a `basis` field (`"rate"` /
  `"streak"` / `"both"` / `null`) recording which test(s) actually
  fired, so the site's "why" text can say something concrete ("On fire:
  active 7-game point streak") instead of only the generic label.
  **"Ice cold" is unaffected** -- there is no streak-based cold test,
  and a streak-qualified "On fire" always wins over a contradictory
  rate-based "Ice cold" read for the same player/window (being on an
  active point streak directly contradicts "ice cold"; see
  `metrics/form.py`'s module docstring and
  `test_streak_qualified_on_fire_wins_over_a_contradictory_rate_cold_read`
  in `pipeline/tests/test_form.py`).

  **NHL calibration (owner-approved 2026-12-17 thresholds, checked
  against real 2026-27 DET data, no live calls -- replayed the 34
  already-ingested games/27 skaters/612 player-games in
  `data/nhl/det/games/`):**

  | `on_fire_min_streak_games` | skaters who ever cleared it | share of player-games flagged |
  |---:|---:|---:|
  | 3 | 7 of 27 (25.9%) | 26 of 612 (4.2%) |
  | 4 | 7 of 27 (25.9%) | 9 of 612 (1.5%) |
  | 5 | 1 of 27 (3.7%) | 1 of 612 (0.2%) |
  | 6 | 0 of 27 (0%) | 0 of 612 (0%) |

  5 stays the NHL `on_fire_min_streak_games` -- it fired exactly once
  all season (L. Raymond's real 5-game streak), which is the right
  shape for a tag meant to flag something rare and real rather than a
  common occurrence. 6 never fired even once in 34 games, which reads
  as too strict rather than as evidence 5 is wrong. `show_streak_min_games`
  (3) is a *display* floor only -- it decides when the plain streak facts
  start showing up in the home page's "Active point streaks" list, not
  when "On fire" can fire.

  **PWHL's `streak_form` values** (`show_streak_min_games` 2,
  `on_fire_min_streak_games` 1, `require_multipoint_game_in_streak`
  true) are wired into the PWHL pipeline and live. PWHL now has real
  per-game skater ice time too (a separate `gameshifts` fetch added
  2026-12-22 -- see `docs/DATA-SOURCES.md` 2.11), so it also gets the
  same rate-based last10-vs-season form test NHL has -- the streak test
  is a *second*, independent path to an "On fire" tag for PWHL, not the
  only one anymore. Its bar still requires an actual multi-point game
  rather than just any 1-game streak (almost every played game would
  otherwise qualify) -- that reasoning didn't depend on being the only
  signal, so it's unchanged.

  **Home page: "Active point streaks."** A top-5 list (current streak
  length, name, position, G/A/P), read straight from
  `team_summary.active_point_streaks` -- same "no stat logic on the
  home page" rule as every other list there, floored at
  `show_streak_min_games` and sorted by streak length (ties broken by
  name).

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

## Shot-location zones (Phase 2, 2026-12-22; PWHL added 2026-12-23)

A skater's page and a goalie's page each show where real shots on the
ice actually came from -- `metrics/shots.py`, fed by a second live call
per game (`sources/nhl.py`'s `parse_play_by_play_shots`, one extra
fetch of the gamecenter play-by-play endpoint; `ingest.py`'s
`ingest_team_shots`). **Net placement (glove side, blocker side, high,
low) was explicitly checked and confirmed NOT available from either
league's public feed** (`docs/DATA-SOURCES.md` 1.10.3/2.12.2) -- this
site only ever says WHERE ON THE ICE a shot came from, never where it
was aimed in the net. That's a real limitation of the public data, not
a corner this project cut.

- **Normalizing coordinates.** Every shot's raw (x, y) location is
  flipped so the SHOOTER's own team always attacks the same direction
  (`x_norm`/`y_norm`) -- otherwise a player's second-period shot map
  would be a mirror image of his first-period one, since teams switch
  ends between periods. NHL's flip uses the real `homeTeamDefendingSide`
  field the NHL's own play-by-play reports per period
  (`docs/DATA-SOURCES.md` 1.10.4) -- not an assumption about which end
  a team "should" be defending. **PWHL has no such field** (2.12.3), so
  its orientation is DERIVED instead of read -- see "PWHL: orientation
  is derived, not read" below.

- **Zones, not exact coordinates -- now a gapless tiling of the real
  offensive zone (real-rink-graphic task, 2026-12-23).** `config/
  leagues.json`'s `shot_zones.zones` carves the offensive zone
  (x∈[25,100]ft, y∈[-42.5,42.5]ft -- real NHL rink dimensions, both
  leagues) into named areas, evaluated in order, first match wins.
  **Both leagues now share the IDENTICAL real-feet zone list**: slot
  and left/right circle (x∈[69,89]ft), high slot and the new left/
  right wing (x∈[54,69]ft -- the wing zones fill a real gap the old
  map had: nothing used to cover that x-band beyond ±16ft of center,
  so a shot there silently fell through to the catch-all), left/right
  point (x∈[25,54]ft -- simplified to just two zones at that depth,
  not three, since real broadcast vocabulary doesn't distinguish a
  third zone that far from the net), and behind the net/low-wide
  (x∈[89,100]ft). A real point inside the offensive zone can no longer
  land in a catch-all -- verified by a build-time test that walks a
  0.5ft grid across the whole offensive zone for both leagues and
  confirms every point resolves to a named zone, never the in-zone
  safety-net catch-all (`other_offensive_zone`, mathematically
  unreachable given the tiling above, kept only as a defensive check).
  A shot outside the offensive zone entirely (neutral zone or a
  defensive-zone attempt) is `long_range_other` (renamed from
  `neutral_other`) -- it still shows as a real row in the zone table,
  just never plotted as a dot on the rink diagram, since its real
  coordinates fall outside the drawn half-rink. This is still a hand-
  drawn, **PROPOSED, not owner-locked** approximation of real hockey
  geography, not an official rink diagram -- treat the exact boundaries
  as a first cut. A zone's shooting percentage (skater) or save
  percentage (goalie) is a **plain count** straight from real shots --
  goals divided by shots that actually reached the goalie (a blocked
  or missed shot was never a chance to score, so it's excluded from
  that specific ratio, same convention as every other shooting-
  percentage number on this site) -- never a rank, percentile, or
  shrinkage estimate. The existing confidence badge next to a player's
  other stats still describes his OVERALL sample size; shot zones
  don't get a separate one.

- **PWHL's shot coordinates are now real feet, not the feed's own raw
  units (real-rink-graphic task, 2026-12-23).** After the existing
  attacking-side mirror (unchanged), `sources/pwhl.py`'s
  `_units_to_feet` rescales PWHL's raw coordinate grid onto the exact
  same real-feet frame NHL already used, via two new config constants
  in `pwhl.shot_zones` (`rink_center_x`/`rink_center_y` were already
  there): `units_per_foot_x` (≈2.854) and `units_per_foot_y` (≈3.5).
  **The two axes are NOT equally well-supported by real data.** The
  x-axis is a strong, goal-anchored fit: a least-squares line through
  4 known anchor pairs (center ice, the blue line, the goal line --
  from where real goals cluster -- and the boards), residuals under
  0.1ft at every anchor. The y-axis has no equivalent cross-check (no
  net-width or similar signal exists in this feed) -- it's fit from
  the empirical half-width of every real raw event coordinate (not
  just shots) across the 3 games on file, a real but weaker form of
  evidence. **`units_per_foot_y` is explicitly PROPOSED, not owner-
  locked, and more provisional than the x-axis figure** -- worth
  revisiting once more PWHL games are on file to firm up the estimate.
  A direct, real consequence: the one real PWHL goal (game 370, period
  1) that used to land in the old `neutral_other` catch-all now lands
  in a proper zone (confirmed by a regression test replaying its exact
  real coordinates) -- all 9 real PWHL goals across the 3 games on file
  now land in named zones, none in a catch-all.

- **The real rink diagram (real-rink-graphic task, 2026-12-23).**
  `ShotDotRink.astro` draws a true offensive-zone half-rink -- blue
  line, goal line, rounded end-boards corners (28ft radius, real NHL
  spec), the net, the goal crease (a true 6ft-radius semicircle), the
  trapezoid behind the net, two faceoff circles with center dots and
  schematic hash marks, and the neutral-zone faceoff dots -- net at
  the TOP. It's drawn in normal (unrotated) real-feet coordinates, then
  the whole group is rotated -90° as a single SVG `<g transform>`,
  which is what actually puts the net at the top with zero per-element
  coordinate math; a shot's already-normalized `(x_norm, y_norm)`
  plots directly with no further transform. Pure SVG attributes and
  CSS classes only -- no inline `style="..."` anywhere, matching this
  site's strict CSP. **The exact same component now serves the goalie
  page too** -- his page used to show an opacity-shaded zone map with
  no real rink markings at all; it now plots the shots he FACED (goal
  against / save) as real dots on the identical rink diagram a skater
  uses. No per-role coordinate flip is needed: a shot's `x_norm`/
  `y_norm` are already normalized so the SHOOTER's own attacking
  direction is positive x, which for a shot FACED by a given goalie
  already points at HIS net. Dot SHAPE (not just color) carries the
  outcome, so colorblind-safe: a goal is a filled star, a save a
  filled circle, a miss a hollow (stroke-only) circle, a block a
  filled square -- a legend below the chart spells out shape+color for
  each. A dot's size is tuned to stay legible at a 375px viewport.

- **The goalie's one-line read is noise-gated, and team-only.** "Allows
  goals from the left circle at a higher rate than the team's other
  goalies this season" only appears when (1) that zone has at least 15
  shots faced, (2) the goalie's total goals-against this season is at
  least 3 (a near-zero total can't support any zone claim at all), and
  (3) his goals-against rate in that zone clears 2.0 standard errors
  above his OWN team's other goalies' rate in the same zone -- the same
  2.0-SE noise-gating idea `metrics/trend.py` already uses for a
  rolling-window trend. **This never compares against the rest of the
  league** -- the pipeline only ingests the team being followed's own
  games, so "how every other team's goalies do in the slot" simply
  isn't data this project has. Below any threshold, the honest read is
  "not enough shots yet to call a weak zone," never a guessed one.

- **PWHL: orientation is derived, not read (orientation-derivation
  task, 2026-12-23).** `capabilities.shot_location` is now `true` for
  PWHL. PWHL's play-by-play has no explicit per-period attacking-
  direction field the way NHL's `homeTeamDefendingSide` does, and an
  earlier empirical check found the two teams don't reliably alternate
  direction by period number the way the standard hockey convention
  would suggest (`docs/DATA-SOURCES.md` 2.12.3) -- so orientation is
  worked out per (game, period, team) instead, from the shots
  themselves (`sources/pwhl.py`'s `derive_period_orientations`, full
  algorithm and real per-game results in `docs/DATA-SOURCES.md` 2.14).
  In order of trust: (1) a team's own goal(s) that period anchor its
  attacking side (a goal is scored at the net the scoring team
  attacks, unambiguous) -- but only if that team's own goals all agree
  on one side; (2) the two teams always attack opposite ends, so one
  team's anchor can infer the other's side; (3) a team's own shot
  median (needs several shots, and must sit clearly away from center)
  cross-checks, never overrides, the goal-based side. **A period is
  marked UNORIENTED, never guessed, whenever the evidence doesn't
  agree** -- no goal either team that period, both teams' own goals
  implying the same side (a physical impossibility), or a team's own
  shot median contradicting its own goal. Re-derivation runs every
  pipeline run, so coverage only grows as more games add goals to
  previously-unresolved periods. Across the 3 real Clutch games this
  season, 133 of 230 shots (about 58%) landed in an oriented period;
  the rest keep their real raw (unnormalized) coordinates in the
  season totals, but are excluded from every zone table/chart/slot
  metric -- every shot-zone section and chart states this coverage
  explicitly ("placed N of M shots this season"), so a page never
  implies more coverage than there really is. An unoriented shot is
  never plotted as a fake dot or folded into a zone count.

## CSS-only shot filters (2026-12-23)

Above a skater's or goalie's shot chart, two real radio-button
fieldsets (Outcome, Strength) and a checkbox ("Show zone outlines")
let a reader narrow what the chart shows -- **with zero JavaScript**,
matching this site's static-output-only, no-client-JS design. Native
`<input type="radio">`/`<input type="checkbox">` + `<label for>` pairs,
wired entirely through CSS's `:has()` selector: every shot dot carries
both an outcome class (`o-goal`/`o-save`/`o-miss`/`o-block`) and a
strength-state class (`s-ev`/`s-pp`/`s-pk`), and a rule like
`.shot-chart:has(#out-goal:checked) .dot:not(.o-goal) { display: none
}` hides everything that doesn't match whichever radio is checked --
multiple facets (an outcome AND a strength) combine automatically,
since each rule only hides what fails ITS OWN condition. A goalie's
outcome fieldset only ever offers All/Goals against/Saves (a block or
a miss never reaches him, so those options never appear there) where a
skater's offers all five (All/Goals/Saves/Misses/Blocks). Every option
label carries a real, build-time-computed count (`Goals (12)`) over
the exact same shot list the chart plots -- never the broader
`total_shots`, which also includes long-range shots that are listed in
the table below but never drawn as a dot.

**`:has()` is evergreen-browser-only** (Chrome 105+, Safari 15.4+,
Firefox 121+) -- on an older browser, none of these rules ever match,
so every dot just stays visible. That's accepted, documented graceful
degradation, not a bug: this site ships no JavaScript to feature-detect
with, by design.

**The zone tables below the chart are never affected by these
filters, on purpose** -- a `(i)` note next to the fieldsets says so
explicitly. CSS can hide/show elements; it can't re-sum a table's own
numbers, so filtering the dots would otherwise leave a table quietly
describing a different set of shots than what the chart is showing.

## Shot summary (by strength state, PWHL Phase 1, 2026-12-23)

The orientation-free counterpart to shot-location zones above, shown
**instead of** that section's real content for a league with real shot
events (`capabilities.shot_events`) but no zone/orientation data
(`capabilities.shot_location` is `false`). As of the orientation-
derivation task (2026-12-23), that's no league right now -- PWHL's
`capabilities.shot_location` flipped to `true`, so PWHL player pages
show the richer zone-based "Shot-location zones" section above
instead, same as NHL. This section (and the `skater_shot_summary_by_
strength`/`goalie_shot_summary_by_strength` functions it reads) stays
in the pipeline as bookkeeping, ready for a future league that has
real shot events but no workable orientation, rather than being
deleted outright.

- **Attempts are a Corsi-style proxy, not every shot actually taken.**
  PWHL's play-by-play has no "missed the net" event type at all
  (confirmed, `docs/DATA-SOURCES.md` 2.13.2) -- "attempts" here means
  on-net (save or goal) plus blocked, same situation NHL's own feed is
  already flagged for elsewhere on this site. "On goal" is attempts
  minus blocks; shooting %/save % are plain counts, exactly the same
  convention the zone-based view already uses (no rank, no shrinkage).
- **PWHL's shot events are ingested once per finished game** (one extra
  live call to `?feed=gc&tab=pxpverbose&game_id=<id>`, `ingest.py`'s
  `ingest_pwhl_team_shots`) and validated against that game's own box
  score (goals, opponent shots-on-goal, per-player blocked shots) --
  see `docs/DATA-SOURCES.md` 2.13.3 for the real, surprising finding
  that the box score's `shots` field, not `shots_on`, is the correct
  thing to check attempts against.
- **Computed for both leagues** (bookkeeping only) -- neither NHL's nor
  PWHL's player pages render this section today, since the richer
  zone-based view above already covers everything it would show and
  more for both.

## Deployment / linemates (Phase 3, 2026-12-22)

A skater's page shows his real **line/pairing** (L1-L4 forward or
D1-D3 defense), his **top-2 linemates at 5-on-5** (by shared ice time,
as a share of his own, restricted to his own position group -- see
below), his **power-play unit** (PP1/PP2, if he's a regular on one),
his most common **penalty-kill partner** (also position-group-
restricted), and his **ice-time split** across even strength / power
play / penalty kill. The home page's **Lines** card shows the same
forward trios, defense pairs, and PP units for the whole team. None of
this is assumed from the hand-maintained "projected lines" that still
appear elsewhere on the home page -- it's measured directly from real
shift data: who was actually on the ice, at the same time, for how
long (`metrics/deployment.py`, `metrics/lines.py`).

- **Linemates are restricted to the player's own position group (bug
  fix, 2026-12-23).** `top_linemates`/`best_pk_partner` used to rank a
  player's shared 5v5/PK ice time against EVERY teammate, forwards and
  defensemen pooled together -- so a defenseman who happened to share a
  lot of ice with a forward could outrank that forward's own real
  linemates and show up in his "top linemates" list. Real example from
  this team's own data: before the fix, Lucas Raymond's (forward) real
  top-3 unfiltered list was Andrew Copp (forward, 60.9% of his own
  5v5 time), **Moritz Seider (defense, 43.3%)**, Viktor Arvidsson
  (forward, 41.1%) -- a defenseman ranked ABOVE one of his two real
  forward linemates. Seider's own unfiltered list had the same problem
  in reverse: Ben Chiarot (defense, 50.4%), Lucas Raymond (forward,
  35.3%), Viktor Arvidsson (forward, 33.7%) -- pushing his real second
  defense partner, Albert Johansson, off the list entirely.
  `filter_overlap_to_group` (`metrics/deployment.py`) now restricts the
  shared-ice-time pool to the player's own position group (forward or
  defense) before ranking, for BOTH 5v5 linemates and PK partner --
  fixed, real result: Raymond's linemates are now Copp and Arvidsson
  (both forwards, nobody else); Seider's are now Chiarot and Johansson
  (both defensemen, nobody else). The display limit also dropped from
  top-3 to **top-2** for both groups (a forward's "Linemates" card
  shows his top 2 forward partners; a defenseman's "D partner" card
  shows his top partner plus any real secondary pairing -- also 2).
  **PP units are deliberately NOT filtered this way** -- a real PP
  unit legitimately mixes forwards and defensemen (usually 4F+1D), so
  showing only same-position partners there would hide real, normal
  PP deployment, not fix a bug. Line clustering (`build_team_lines`,
  the L1-L4/D1-D3 groupings) and line effectiveness were ALREADY
  correctly position-scoped before this fix (verified, not just
  assumed) -- the bug was isolated to the single-player "top linemates"
  list.

- **How a line/pairing is built.** Every pair of teammates' shared
  5-on-5 ice time (in seconds, summed across every included game) is
  fed into a simple, fully deterministic greedy-clustering algorithm
  (`cluster_into_units`): start every eligible player as his own
  group, then repeatedly merge whichever two groups (up to line size)
  have the highest *average* shared ice time between their members,
  until no further merge is possible without exceeding a trio/pair.
  This is why two players with identical total ice time can still land
  on different lines -- what matters is whether they were actually on
  the ice together, not how much each played in isolation. PP units
  are clustered the same way, but from power-play overlap instead, and
  pool forwards and defensemen together (a real PP unit is usually a
  mix, e.g. 4 forwards + 1 defenseman) rather than being split by
  position the way 5-on-5 lines are. Penalty kill is reported per
  player as a single best partner, not a clustered unit -- teams roll
  PK pairs far less rigidly than a real 5-on-5 line or PP unit, so
  forcing one into a "line" would overstate how fixed it actually is.

- **Strength state is derived, not reported.** Neither league's public
  feed says outright "this stretch of the game was a power play" --
  it's derived by counting how many of each team's own skaters were on
  the ice at every second (a sweep over real shift start/end times)
  and comparing the two counts. Real shift data is recorded to the
  nearest second, and two teammates on the same team routinely end a
  shift in the exact same recorded second while the replacement
  doesn't start until a second later -- this creates a brief, spurious
  "we're a skater short" reading around almost every line change and
  penalty call. A smoothing pass (`smooth_strength_segments`, a
  majority-vote filter over a short window -- 5 seconds by default,
  `config/leagues.json`'s `deployment.min_strength_segment_seconds`)
  meaningfully reduces this noise without changing a game's own overall
  even-strength/power-play/penalty-kill totals by any real amount, but
  it is a real mitigation, **not a cure** -- a genuinely real penalty
  kill, checked against a real PWHL game, still didn't collapse to one
  perfectly clean block at any smoothing width that also kept the
  window's own totals stable. **This site never shows or implies a
  single instant's strength state** -- only ice-time sums over a whole
  game or longer, which is exactly what a few seconds of occasional
  miscounting can't meaningfully distort.

- **Scoped to games with real shift data on file -- never every game
  played, and never assumed current.** The NHL's primary shift-chart
  API has a real, confirmed lag (`docs/DATA-SOURCES.md` 1.10.2) and its
  legacy HTML-report fallback for games still in that lag window is
  now confirmed **dead** -- every attempt to fetch it 404s
  (`docs/DATA-SOURCES.md` 1.10.5). In practice, that means a real NHL
  team's shift coverage right now is **well under half its games
  played**, in a scattered (not simply "the most recent N") pattern.
  Both the player Deployment section and the home page's Lines card
  always say so explicitly -- "based on N of M games with shift data,
  through `<date>`" -- rather than imply these are tonight's lines or
  a full season's worth. The one game that failed its own internal
  reconciliation check (a derived ice-time total that didn't match the
  real box score within a few seconds -- see `docs/DATA-SOURCES.md`'s
  Phase 3 log entry) is permanently excluded, by design: a looser
  tolerance would risk quietly contaminating every real linemate share
  computed from it. PWHL's coverage is complete for every game ingested
  so far (its shift feed has no equivalent lag or dead fallback), so
  its Lines/Deployment sections read "ok" with full coverage -- the
  gap described above is an NHL-specific, real data-availability
  problem, not a limitation of this feature's own design.

- **"Last N games" means the last N games THAT HAVE shift data, not
  the team's literal last N games on the schedule.** An earlier version
  of this feature required the team's actual last `window_games` games,
  BY FULL SCHEDULE, to **all** have shift data before showing a last-N
  scope at all -- given NHL's scattered coverage gaps, that was almost
  never true, so the NHL's last-N view was essentially always missing.
  Fixed (schema_version 16): `last_n` is now built from the most recent
  `window_games` games that actually have shift data (a strict subset
  of `season`, never shown when it would just duplicate it), and it's
  always labelled with its own real dates -- "last 5 games with shift
  data, Nov 12 to Dec 3" -- rather than a bare count. A separate
  `latest_game_date` (the team's actual most recently *played* game,
  regardless of shift coverage) lets the site flag it honestly when
  that window is older than the team's latest game: "the team's played
  more recently than this -- shift data only covers games through
  `<date>`." This is a real, expected state for the NHL right now, not
  a bug -- PWHL's complete coverage means its last-N view is reliably
  current.

- **Unavailable games never bias a share.** Every sum and share in a
  Deployment/Lines scope is computed only over the games that actually
  have shift data for that team -- a missing game is simply absent
  from the sum for *everyone*, never treated as zero ice time for one
  player while a teammate's games all happen to be covered. This keeps
  "33% of his own 5v5 time with X" an honest statement about the games
  actually measured, not an artifact of which games happened to survive
  the coverage gap.

### Deployment card: four further reads ("Deeper look," 2026-12-23)

Below the existing role/linemates/TOI-split block, each scope (season
and, where it exists, the last-N window) now shows a small "Deeper
look" grid of four more numbers, all computed from data already on
disk -- no new fetch for any of them.

- **Special-teams time, ranked against his own position group.**
  Where this player's own power-play and penalty-kill ice time ranks
  among his teammates in the SAME position group (forward vs.
  defense) this scope -- "PP: 2 of 7" means 2nd-most power-play time
  among the 7 forwards (or defensemen) who had any at all. Shown only
  for whichever of PP/PK he actually has time on; a player with
  neither shows an honest "no power-play or penalty-kill time yet"
  instead of a forced rank.

- **Shift length vs. his group.** His own average shift length
  compared to his position group's own pooled average (total shift-
  seconds divided by total shifts across every teammate in that group
  with any shift data this scope -- a usage-weighted mean, so a
  handful of short-shift call-ups don't swing it as much as the
  group's real total ice time does). Labelled "longer than," "shorter
  than," or "about the same as" his group's average, past a small
  +/-5-second threshold (not yet validated against real data the way
  the style/form thresholds are).

- **On-ice impact (5-on-5 shot-attempt share).** This is the same
  shot-attempt-share idea the Lines card's "most/least effective line"
  ranking already uses for a forward trio (shots plus misses plus
  blocks, both ways, while the group is on the ice at 5-on-5, shrunk
  toward the team's own 5v5 baseline) -- just applied to ONE player's
  own ice time instead of three players' shared ice. "On ice: 50%"
  means that while this player himself was on the ice at 5v5, his team
  took half of all 5v5 shot attempts; compared against "off ice: 49%"
  (the same number for the rest of the team's 5v5 shifts without him),
  it's a rough read on whether play tilts toward his team more when
  he's out there. A confidence badge (Early read/Settling/Established)
  appears the same way it does everywhere else this shrinkage approach
  is used; below a minimum amount of his own 5v5 ice time with shot
  data on file, this honestly says "not enough 5v5 ice time with shot
  data on file yet" rather than showing a number built from almost
  nothing (the same floor-before-candidacy principle the Lines card's
  trio ranking already follows).

- **With vs. without his top linemate.** The same on-ice-share idea
  again, but split by whether his own top 5v5 linemate (from the
  linemates list just above) was ALSO on the ice at that moment --
  "With him: 47% -- without him: 55%" compares shot-attempt share
  during shifts they shared against shifts he played without that
  linemate. A player with no regular 5v5 linemate yet this scope, or
  who hasn't shared enough ice time with his to compare, gets an
  honest "no regular 5v5 linemate yet" / "hasn't shared enough 5v5 ice
  time... yet" message instead of a number.

None of these four adjusts for opponent strength, zone starts, or who
a player is deployed against -- same caveat the Lines card's trio
ranking already carries, stated on the section's own `(i)` info icon,
not just here. Built for both NHL and PWHL (reusing the exact same
`line_effectiveness_supported` capability gate that feature already
uses, since both depend on the same shift + shot-event data -- no
separate capability flag was added). See `metrics/impact.py`
(on-ice/with-without) and `metrics/lines.py`'s `_special_teams_rank`/
`_shift_length_vs_group` (the two cheaper reads).

## Line effectiveness (forward-trio shot-attempt share, 2026-12-23)

The home page shows the season's **most effective** and **least
effective** forward line, where "effective" deliberately does **not**
mean "scored a lot" -- a checking line that suppresses the other
team's chances without racking up points is doing exactly its job, and
this feature is built so it can show up as the *best* line on the
roster, never penalized for a quiet box score
(`metrics/line_effectiveness.py`).

- **What counts as a "line" here.** Every forward trio that shared any
  5-on-5 ice time at all -- not just the clustered L1-L4 lines above --
  is a candidate: two centers who happened to share a few shifts
  together with a rotating third winger are just as eligible as an
  established top line, as long as the trio clears a minimum shared-TOI
  floor (below). This is a different, wider pool than the Lines card's
  clustered L1-L4 -- a trio can appear here even if `cluster_into_units`
  never grouped those three players as one of its four lines.

- **The metric: shot-attempt share, not goals.** For every stretch of a
  game where all three members of a trio were on the ice together at
  5-on-5 (derived from real shift data, the same per-second sweep
  `metrics/deployment.py` already uses elsewhere), every shot attempt in
  that window -- goal, shot-on-goal save, miss, or blocked shot, both
  for and against -- is counted. A shot's own `strength_state` (derived
  upstream from the league's own situation code, independent of the
  shift-based skater count) decides whether it counts as 5-on-5, not a
  second shift-based classification -- using two independently noisy
  5-on-5 classifiers against each other would double the noise at
  exactly the moments (line changes, penalty calls) that are already
  the hardest to classify cleanly. **Shot-attempt share** is
  `attempts_for / (attempts_for + attempts_against)` -- the fraction of
  all 5-on-5 shot attempts, with that trio on the ice, that went the
  Red Wings'/Clutch's way. A trio is ranked by this share, **never by
  goals**. Goals are still shown, for context, because a reader will
  reasonably want to know -- but a checking line that allows nothing
  and hasn't scored outranks a line that scored on a hot night while
  getting badly outshot, and the reverse is just as true: a line that's
  both scoring AND winning the shot battle outranks one that's merely
  riding good luck on the scoreboard. This is the same reasoning behind
  not using a single game's results as a verdict -- a few bounces one
  way or the other decide a small sample's goal total far more than
  they decide who actually controlled the run of play.

- **The baseline: the team's own 5-on-5 average, same games.** A raw
  share means nothing on its own without something to compare it to.
  The baseline here is this team's own total 5-on-5 attempts-for and
  attempts-against, summed across every game that qualifies for this
  feature (below), divided back into a rate and a share -- i.e., "how
  this team does on average at 5-on-5," not a league-wide number (there
  is no cross-team pool to compare against, the same situation
  `shots.py`'s zone insight is already in). This intentionally
  includes the trio's own ice time in that average rather than
  excluding it: a "baseline excluding this trio" would need a different
  baseline per trio, and would be noisiest for exactly the line with
  the most ice time to subtract -- usually the team's own top line,
  the one readers care about most. One shared, simpler baseline, a
  real judgment call, documented here rather than hidden in the code.

- **Noise handling: shrinkage toward the baseline, plus a confidence
  tier.** A trio's raw for/against rates are blended toward the team
  baseline using the same statistical-shrinkage tool already used for
  early-season player percentiles (`metrics/shrinkage.py`'s
  `shrink_rate` -- see `info.confidence_tier`'s plain-language
  explanation for what shrinkage means and why). The blend weight is a
  prior strength in shared minutes (`shrinkage_k_minutes`, below) --
  the less shared ice time a trio has actually played, the harder its
  numbers get pulled toward the team's own average rather than taken at
  face value. `shrunk_attempt_share` (not the raw share) is the actual
  ranking key. A trio's `confidence_tier` (the same
  established/settling/early_read/insufficient vocabulary used
  everywhere else on this site, but tiered against shared trio minutes
  as its own exposure unit, never a per-player pool) shows on its card
  as an early-read-style badge whenever it isn't "established."

- **The floor: never ranking a trio with too little shared ice time.**
  A trio below `min_shared_toi_minutes` (below) is never enumerated as
  a candidate at all -- not ranked, not shown, not counted toward "not
  enough trios." If fewer than two trios clear the floor across the
  qualifying games, the whole feature shows an honest "not enough
  shared ice time yet to rank lines this way" state instead of forcing
  a ranking out of noise (there is no such thing as a meaningful "most
  effective line" from one trio, or zero).

- **The style label: read off the shrunk numbers, not invented.** Each
  ranked trio gets one style tag, computed purely from how its shrunk
  for/against rates compare to the team baseline, both sides checked
  against a configured threshold (`style_threshold_attempts_per_60`,
  below): clearly better than baseline on BOTH sides is `two_way`;
  better on offense only is `drives_offense`; better on defense only
  (allows clearly fewer attempts, while its own offense is merely
  average or better) is `suppresses_chances`; worse on both sides is
  `getting_outshot`; anything inside the threshold band on both sides
  is `balanced`. Thresholds are in `config/leagues.json`, marked
  PROPOSED -- not yet checked against more than one real season the
  way the style-archetype thresholds elsewhere on this site were.

- **Coverage: only games with BOTH shift data and shot-event data on
  file, AND (PWHL only, see below) a reliable scorer-on-ice check.**
  This feature needs more than the Lines card does -- a game without
  shot events can't contribute an attempt count even if it has full
  shift data. The home page always states the real cut: "based on N
  of M games with both shift and shot data, `<since date>` to
  `<through date>`." For the NHL, this is a *subset* of the games the
  Lines card itself can use (which only needs shift data), so this
  feature's own "N of M" can legitimately be smaller than the Lines
  card's.

- **Both leagues as of 2026-12-23 (PWHL Phase 1+2 shot-event task).**
  PWHL now has real shot-event ingestion (`docs/DATA-SOURCES.md` 2.13)
  -- `capabilities.line_effectiveness` is `true` for PWHL too, and its
  forward trios get attributed shot attempts exactly the same way
  NHL's are, same code path, same noise gates, not loosened for PWHL's
  smaller sample. One PWHL-specific extra gate: a game whose
  scorer-on-ice alignment check (did the pxp feed's goal scorers
  actually match the gameshifts feed's on-ice players, at the real
  elapsed second) falls below `ingest.py`'s
  `SCORER_ON_ICE_RELIABILITY_THRESHOLD` has its shots written (its
  simpler per-player shot-summary table still works -- that doesn't
  need shift alignment at all) but is excluded from THIS feature's
  qualifying set specifically, since a misaligned game would attribute
  shots to the wrong trio. With only 3 real PWHL games on file as of
  this writing, expect mostly `early_read`/`settling` confidence tiers
  or a below-floor trio outright -- that's the honest, correct result
  of a small sample, not a bug. **Slot-zone metrics, as of the
  orientation-derivation task (2026-12-23):** `slot_for`/
  `slot_against`/their per-60 rates are now real, non-null numbers for
  a PWHL trio whose shared ice time overlaps an ORIENTED shot period
  (see "Shot-location zones" above) -- computed from that oriented
  subset only, same as any other zone metric on this site. A trio
  whose shared ice time happens to fall entirely in unoriented periods
  still gets `null` there (never a false `0`); the site hides that row
  entirely rather than showing an empty dash
  (`LineEffectivenessCard.astro`'s `showSlotRow`), exactly as it always
  did for a league/trio with no usable zone data at all.

- **What this does *not* adjust for.** No opponent strength, no zone
  starts, no quality of competition, and no deployment context at all.
  A line that's always sent out against the other team's best players,
  or starts most of its shifts deep in its own zone, will look worse
  here than its real two-way value -- and a line that gets consistently
  easier matchups or more offensive-zone starts will look correspondingly
  better. This is the same limitation `docs/METRICS.md`'s existing
  "Data and limitations" section already names for the rest of this
  site, carried through here explicitly rather than left for a reader
  to assume away. Shown on the card itself via the `(i)` info icon, not
  buried only in this doc.

- **Chosen floors and prior strengths (PROPOSED, `config/leagues.json`'s
  `line_effectiveness` block, not yet owner-locked against real data the
  way the style/form thresholds elsewhere on this site were):**
  - NHL: `min_shared_toi_minutes` 20, `established_shared_toi_minutes`
    60 (3x the floor), `settling_exposure_fraction` 0.5,
    `shrinkage_k_minutes` 30 (between `shots_per_60`'s k=20 and
    `points_per_60`'s k=120 -- a trio's shot-attempt rate is noisier
    than an individual stat but not as slow-settling as a point rate),
    `style_threshold_attempts_per_60` 4.0.
  - PWHL: season-length-scaled as of the tier-scaling task (2026-12-23,
    see "Confidence tiers scaled to season length" above) --
    `min_shared_toi_minutes` 7, `established_shared_toi_minutes` 22,
    `established_min_shared_attempts` 40, `shrinkage_k_minutes` 10
    (unchanged -- a statistical unit, not scaled by season length),
    same style threshold. Real computed numbers against the 3 real
    Clutch games on file sanity-check cleanly: the season's most-
    effective trio (~40.5 shared minutes, 53 combined attempts) lands
    in `established`, clearing both the minutes threshold and the new
    attempts floor; the least-effective trio (~9.5 shared minutes)
    lands in `early_read`. Still **PROPOSED, not owner-locked** -- 3
    games is too small a sample to lock anything against, the same
    caveat every other PWHL threshold on this site carries until a
    fuller season exists to check it against.
