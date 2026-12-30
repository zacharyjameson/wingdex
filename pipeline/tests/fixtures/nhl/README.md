# NHL test fixtures

Small, real, trimmed subsets of actual API responses captured during
Phase 0 probing on 2026-12-15 (see `/docs/DATA-SOURCES.md`). Nothing here
is invented -- every field and value was observed live and then trimmed
down (fewer players, fewer games) for size. Tests and `--source fixtures`
CLI runs read these instead of the network, so tests never hit the real
API.

- `schedule_det.json` -- trimmed `club-schedule-season/DET/now` response:
  the real `currentSeason`/`previousSeason`, plus the 1 finished
  regular-season game that matches `boxscore_2026020521.json`
  (`gameState: "OFF"`, `gameType: 2`) and 2 finished **preseason** games
  (`gameState: "FINAL"`, `gameType: 1`). The preseason rows are real data
  too -- kept
  specifically because they show the NHL API uses a different
  `gameState` string (`"FINAL"`) for finished preseason games than for
  finished regular-season games (`"OFF"`), which is exactly the kind of
  thing that would silently break a naive "gameState == OFF means
  finished" filter. The pipeline's finished-game filter checks both
  `gameState == "OFF"` and `gameType == 2` for this reason.

- `boxscore_2026020521.json` -- trimmed `gamecenter/2026020521/boxscore`
  (FLA @ DET, 2026-12-12, real final game): 3 forwards, 2 defense, 2
  goalies per team instead of full rosters.

- `skater_summary.json` / `skater_realtime.json` -- real season-to-date
  rows for exactly the 5 DET skaters kept in the boxscore fixture (Dach,
  Copp, Raymond, Chiarot, Johansson), fetched with an explicit
  `playerId in (...)` filter so the fixture and the boxscore fixture
  refer to the same real players.

- `goalie_summary.json` -- real season-to-date rows for the 3 goalies
  (2 DET, 1 FLA) who appear in the boxscore fixture.

- `career_skater_summary_8481523.json` / `career_skater_realtime_8481523.json`
  -- Kirby Dach's (playerId 8481523) real, complete regular-season career
  history, captured 2026-12-16 with a `playerId=8481523 and gameTypeId=2`
  filter and no season filter (confirmed live: this returns every
  regular-season row of a player's career, across every team, in one
  call -- see `docs/DATA-SOURCES.md`). 8 rows, 2019-20 through 2026-27,
  spanning three teams (CHI, MTL, DET) including one multi-team row
  (`"MTL,DET"`, the current season). Used as the "career baseline exists
  and clears the minimum-sample bar" fixture case for
  `metrics/career.py` -- excluding the current season, Dach's prior
  career is 306 GP / ~300,469s TOI, both well above the
  `CAREER_MIN_PRIOR_GAMES` / `CAREER_MIN_PRIOR_TOI_SECONDS` thresholds.

- `career_goalie_summary_8474593.json` -- Jacob Markstrom's (playerId
  8474593) real, complete career history, same capture method, 17 rows
  (2010-11 through 2026-27, five teams including a FLA-to-FLA round
  trip). Used as the goalie "career baseline ok" fixture case --
  excluding the current season, his prior career is 16,739 shots
  against, far above `CAREER_MIN_PRIOR_SHOTS_AGAINST`.

- `career_goalie_summary_8485545.json` -- Michal Postava's (playerId
  8485545) real career history: exactly 1 row, the current (2026-27)
  season. Used as the real "no prior NHL seasons" fixture case --
  excluding the current season leaves zero prior rows.

- `career_skater_summary_8477429.json` / `career_skater_realtime_8477429.json`
  (Andrew Copp, 13 seasons, WPG/NYR/DET), `career_skater_summary_8482078.json`
  / `career_skater_realtime_8482078.json` (Lucas Raymond, 6 seasons, DET
  only), `career_skater_summary_8481607.json` / `career_skater_realtime_8481607.json`
  (Albert Johansson, 3 seasons, DET only), `career_skater_summary_8475279.json`
  / `career_skater_realtime_8475279.json` (Ben Chiarot, 14 seasons,
  WPG/MTL/FLA/DET), and `career_goalie_summary_8480193.json` (Daniil
  Tarasov, 6 seasons, CBJ/FLA/DET) -- the real career history for the
  remaining skaters/goalie in the boxscore fixture (every DET player who
  dresses in `boxscore_2026020521.json` needs a career fixture, or
  `compute_and_write_player_metrics`'s end-to-end test would fail trying
  to fetch a career baseline for a player with no fixture file). All five
  clear the career minimum-sample bar (`status: "ok"`) once the current
  season is excluded.

- `shiftchart_2026020367.json` -- trimmed `stats/rest/en/shiftcharts`
  response (NYI @ DET, 2026-11-21, real final game -- chosen because
  this is the specific game `docs/DATA-SOURCES.md` 1.10.1 already
  documents as having shift data published, unlike later games
  affected by the ~3-4 week lag): real rows for 4 DET skaters + DET's
  goalie (John Gibson) + 3 NYI skaters + NYI's goalie, trimmed from the
  real 38-player/797-row response, plus every real `typeCode` 505 goal
  marker (kept specifically to exercise the "filter these out, they
  have no duration" parsing rule). Andrew Copp's (playerId 8477429)
  1211s total reconciles exactly to the real boxscore TOI already
  documented in 1.10.1.

- `shiftreport_TH_2026020417.html` / `shiftreport_TV_2026020417.html`
  -- trimmed real `nhl.com/scores/htmlreports/20262027/{TH,TV}2026020417.HTM`
  pages (the game 1.10.2 names as affected by the shiftcharts API's
  publication lag, and the one the follow-up HTML-report probe fetched
  live): TH keeps 9 real DET players (Chiarot, Dach, Copp, Compher,
  A. Johansson, Seider, Kolesar, Finnie, and goalie John Gibson); TV
  keeps 3 real NSH skaters (Wilsby, Struble, Forsberg) and goalie Justus
  Annunen. Trimmed by truncating whole `<table>`-per-player blocks (the
  report's own repeating unit), never by hand-editing cell values --
  every number is real. Ben Chiarot's 28 shifts / 1478s total matches
  the real reconciliation already recorded in 1.10.2 exactly.

- `shiftchart_2026020521.json`, `shiftreport_TH_2026020521.html` /
  `shiftreport_TV_2026020521.html` -- NOT real responses, unlike every
  other fixture in this directory. These exist solely so
  `test_cli.py`'s full-pipeline integration tests (which run the whole
  `wingdex-pipeline run --source fixtures` path, including the new
  `ingest_team_shifts` step, against the main fixture game
  `boxscore_2026020521.json`) don't crash with a missing-file error.
  `shiftchart_2026020521.json` is `{"data": [], "total": 0}` -- a
  faithful stand-in for the real, confirmed-live shape of a
  not-yet-published game (docs/DATA-SOURCES.md 1.10.2), which correctly
  sends `ingest_team_shifts` down the HTML-report fallback path. The two
  HTML files deliberately contain no player shift tables at all, so
  `parse_html_shift_report` raises `HtmlShiftReportParseError` on them
  (same as a genuine unexpected page shape would) and `ingest_team_shifts`
  marks this one game's shifts "unavailable this run" rather than
  crash -- exercising that exact fail-closed path end to end. The real
  parsing logic itself is already tested against real responses via
  `shiftchart_2026020367.json` and `shiftreport_{TH,TV}_2026020417.html`
  above; these three exist only to keep the CLI integration tests
  running, not to test parsing correctness.

- `roster_det.json` -- bio task (2026-12-23): a trimmed
  `roster/DET/current` response, real data (captured 2026-12-15, cached
  at `.cache/det-roster.json` from an earlier, unrelated probe --
  reused here rather than spending a fresh live call), down to exactly
  the 7 DET players this fixture set's `skater_summary.json`/
  `goalie_summary.json` already track (Chiarot, Copp, Dach, A.
  Johansson, Raymond, Tarasov, Postava) -- every `heightInInches`/
  `weightInPounds`/`shootsCatches` value here is real, observed data,
  not invented. Markstrom (8474593, the one FLA goalie in
  `goalie_summary.json`) is deliberately absent: he's an opponent, not
  a DET roster player, and `metrics/bio.py`'s `ensure_nhl_bio` is only
  ever called with this team's own tracked skater/goalie ids (from
  `skater_rows`/`goalie_rows`, themselves DET-only), so a landing-call
  fallback fixture for him was never needed.

- `standings_now.json` -- team-data task (2026-12-30): trimmed real
  `/v1/standings/now` response, captured live 2026-12-30, down to 6
  real teams (CAR, FLA, TBL, BOS, DET, TOR -- note CAR is Metropolitan,
  the other 5 are Atlantic, deliberately kept to exercise the "division
  table only includes the tracked team's own division" filter). Every
  field (points, GF/GA, home/road splits, streak, wildcard/conference/
  division sequence numbers) is real, unedited data for those 6 teams
  -- the `leagueSequence` values (e.g. DET's real 28th-of-32) are also
  real and NOT rescaled for the trimmed set, so a standalone CLI smoke
  run against this fixture will print a real-looking-but-out-of-context
  "28 of 6" league rank; this is expected and doesn't affect test
  assertions, which check against config-patched expectations (see
  `tests/test_team_record.py`).

- `team_summary.json` -- team-data task (2026-12-30): trimmed real
  `stats/rest/en/team/summary` response, same live capture, same 6
  teams (matched by full team name, since that's this endpoint's own
  join key -- see `sources/nhl.py`'s `_TEAM_FULL_NAME_TO_ABBREV`).
  Real GF/GP, GA/GP, PP%/PK%, shots-for/against per game, faceoff% for
  each of the 6 teams.

- `schedule_det.json` also gained, in the team-data task (2026-12-30), a
  real `gameOutcome.lastPeriodType: "SO"` field and real
  `homeTeam.score`/`awayTeam.score` values (4-5) on its one existing
  finished regular-season game, plus one additional real, still-future
  game (`2026020538`, DET host LAK, `gameState: "FUT"`) -- both drawn
  from the same real `club-schedule-season/DET/now` response this
  fixture was always trimmed from, just not needed by any test before
  this task. Used by `build_recent_results`/`build_upcoming_games`
  (`sources/nhl.py`) and their tests in `tests/test_team_record.py`.

If the NHL changes a field name or response shape, re-probe (see
`docs/DATA-SOURCES.md`) and regenerate these rather than hand-editing
them -- they should always be traceable to a real response.
