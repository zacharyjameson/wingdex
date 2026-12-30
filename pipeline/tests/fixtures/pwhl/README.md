# PWHL test fixtures

Small, real, trimmed subsets of actual PWHL/HockeyTech (LeagueStat) API
responses captured during Phase 0 probing (2026-12-19/22, see
`/docs/DATA-SOURCES.md` section 2) against the Detroit Clutch's real
2026-27 season (season_id 11). Nothing here is invented -- every field
and value was observed live via `.cache/pwhl-*.json` and then trimmed
(fewer players, fewer schedule rows) for size. The JSONP wrapper
(`strip_jsonp`) is exercised separately against real raw text in
`test_pwhl_parsing.py` -- these fixture files are already unwrapped to
plain JSON for simplicity, since `PWHLFixtureSource` doesn't need to
re-test that step on every fixture read.

- `seasons.json` -- trimmed `?feed=modulekit&view=seasons` response:
  the real top few rows, including season_id 11 ("2026-27 Regular
  Season") and season_id 10 ("2026-27 Pre-Season") side by side, so
  `latest_regular_season`'s "Regular Season" filter is exercised against
  a real non-regular-season row too.

- `teams.json` -- trimmed `?feed=modulekit&view=teamsbyseason` response:
  Detroit Clutch (id 10, code DET) plus New York Sirens (id 4, code NY --
  the real opponent in `gamesummary_373.json`) and Toronto Sceptres (id
  6), instead of all 12 teams.

- `schedule_det.json` -- trimmed `?feed=statviewfeed&view=schedule`
  response for the Clutch: game 373 (home vs. NY, final score 3-2,
  `game_status: "Final"` -- a real finished game) and game 386 (home vs.
  Vancouver, not yet played, `home_goal_count`/`visiting_goal_count`
  both the literal string `"-"`). Game 370 (the Clutch's other real
  finished game as of this probe, an away OT win at Vegas) is
  deliberately NOT included here: Phase 0 only ever fetched game 373's
  own gamesummary, and fabricating a `gamesummary_370.json` would
  violate "never invent fields/endpoints/data" -- so the fixture
  schedule only lists finished games this fixture set can actually back
  up with a real gamesummary.

- `gamesummary_373.json` -- trimmed `?feed=gc&tab=gamesummary&game_id=373`
  response: 3 of the Clutch's home skaters (Cayla Barnes, Mia Biotti,
  Stephanie Markowski) and both home goalies (Andrea Brändli, who played
  the full 60:00, and Alice Philbert, a real dressed-but-unused backup
  with `seconds: 0` -- kept specifically to exercise the same
  zero-TOI-goalie exclusion filter the NHL side already has), plus 3 of
  the visiting Sirens' skaters and 1 visiting goalie, instead of full
  rosters.

- `skaters_season.json` -- trimmed `?feed=statviewfeed&view=players&
  position=skaters` response: the exact 3 Clutch skaters kept in
  `gamesummary_373.json`'s home lineup (Cayla Barnes, Mia Biotti,
  Stephanie Markowski -- required, so `compute_and_write_player_metrics`'s
  own fail-closed "ingested game-log player must appear in the league
  peer table" check has real data to pass against), plus 4 more real
  Clutch skaters and 5 other league skaters for a reasonably-sized
  cross-team peer pool.

- `goalies_season.json` -- trimmed `?feed=statviewfeed&view=players&
  position=goalies` response: the Clutch's one goalie with a row
  (Andrea Brändli) plus 3 other league goalies.

- `pxpverbose_373.json` -- trimmed `?feed=gc&tab=pxpverbose&game_id=373`
  response (Phase 1, PWHL shot events, 2026-12-23): the real `shot`/
  `blocked_shot` events for exactly the 6 skaters already kept in
  `gamesummary_373.json`/`gameshifts_373.json` (Cayla Barnes, Mia
  Biotti, Stephanie Markowski for DET; Elle Hartje, Grace Wolfe, Emma
  Peschel for NY) -- 10 real events, captured from `.cache/pwhl-
  game373-pxp.json` (the real, cached Phase D probe response), not
  invented. None of these 6 players scored in the real game, so this
  fixture intentionally has zero `goal` events -- the scorer-on-ice
  alignment check (`ingest.py`'s `_scorer_on_ice`) is exercised against
  real data with real goals in `test_pwhl_shots.py` instead, using
  hand-built event dicts shaped exactly like the real envelope
  observed here (clearly labeled synthetic in that test), not a second,
  larger fixture file.

No fixture here currently reproduces the one ambiguous bare `"F"`
position code documented in `docs/DATA-SOURCES.md` 2.9.3 (it wasn't
present in this particular skaters-season snapshot) -- that skip-with-
warning path is covered by a synthetic row in
`test_pwhl_parsing.py::test_unclassifiable_position_is_skipped_not_fatal`
instead, clearly labeled as synthetic in the test itself.

- `scorebar.json` -- team-data task (2026-12-30), REGENERATED same day
  (PWHL points-rule bug fix): trimmed real
  `?feed=modulekit&view=scorebar` response, re-sliced from the same
  underlying `.cache/pwhl-scorebar.json` live capture used for the
  team-data task above. No dedicated PWHL standings endpoint exists (3
  live probes against this feed all failed -- see
  `docs/DATA-SOURCES.md`'s team-data entry), so this feed stands in.
  The ORIGINAL cut of this fixture (trimmed by a prior task) dropped
  the `GameStatusStringLong` field entirely, which made it unusable
  once `parse_pwhl_standings` was rewritten to classify each game's
  real finish type (regulation/overtime/shootout) from that exact
  field -- every row would have classified as "undeterminable" and
  been excluded. Re-cut to every one of season_id 11's real completed
  games (37, confirmed via `GameStatus == "4"`: 27 `"Final"`
  (regulation), 6 `"Final SO"` (shootout), 4 `"Final 1st OT"`
  (overtime)) plus Detroit's own 18 real scheduled games, 55 rows
  total, with every field the live feed actually returns kept intact
  (nothing hand-added). Covers all 12 real teams, both real
  conferences ("Eastern"/"Western"), and real examples of every finish
  type `pwhl_game_finish_type` needs to classify. Detroit's own 5 real
  finished games in this cut: OTL at Vegas (12/06), W vs. NY (12/12), W
  vs. VAN (12/19), OTL vs. OTT (12/23), W vs. TOR (12/28) -- 3 RW / 0
  OTW / 2 OTL / 0 RL under the league's real 3-2-1-0 points system, 11
  points.
