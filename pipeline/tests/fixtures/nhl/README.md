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

If the NHL changes a field name or response shape, re-probe (see
`docs/DATA-SOURCES.md`) and regenerate these rather than hand-editing
them -- they should always be traceable to a real response.
