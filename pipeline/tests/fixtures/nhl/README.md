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

If the NHL changes a field name or response shape, re-probe (see
`docs/DATA-SOURCES.md`) and regenerate these rather than hand-editing
them -- they should always be traceable to a real response.
