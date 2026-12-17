# Data sources (Phase 0 findings, with one Phase 1 addendum)

This document records what we actually observed by calling the real NHL and
PWHL (HockeyTech/LeagueStat) endpoints on **2026-12-15**. Both APIs are
unofficial, undocumented, and can change without notice. Nothing below is
assumed from community docs without being verified live — where community
references (NHL-API-Reference, PWHL-Data-Reference) pointed us at an
endpoint, we hit it ourselves and recorded the actual response shape.

All raw responses used to write this doc were cached locally under
`.cache/` (gitignored, not committed) and fetched with a descriptive
User-Agent, one request at a time with short pauses between calls. No test
in this repo will ever hit these APIs live — tests use small committed
fixtures.

Probe games used (real, finished, current-season):
- **NHL:** `FLA @ DET`, 2026-12-12, game ID `2026020521`.
- **PWHL:** `New York Sirens @ Detroit Clutch`, 2026-12-12, game ID `373`,
  final score 3-2 Detroit.

---

## 1. NHL API (api-web.nhle.com / api.nhle.com)

Two distinct hosts, both unofficial:
- `api-web.nhle.com/v1/...` — schedules, boxscores, play-by-play, rosters,
  per-player game logs. Returns **HTTP 307 redirects** on some calls — a
  plain `curl` without `-L` gets an empty body; always follow redirects.
- `api.nhle.com/stats/rest/en/...` — the league-wide stats warehouse
  (season aggregates across all skaters/goalies). This is a different
  product from the api-web host and uses a query-builder style API
  (`cayenneExp` filter, JSON-encoded `sort`).

### 1.1 Schedule: `GET /v1/club-schedule-season/{TEAM}/now`

Example: `https://api-web.nhle.com/v1/club-schedule-season/DET/now`

Returns the **entire season's** schedule for the team (88 games for DET
this season, including unplayed future games), not just "now". Each game
has a `gameState` field; finished games are `"OFF"` (observed) — community
docs also mention `"FINAL"` but we only observed `"OFF"` for completed
games. Trimmed shape:

```json
{
  "currentSeason": 20262027,
  "games": [
    {
      "id": 2026020521,
      "gameDate": "2026-12-12",
      "gameState": "OFF",
      "gameType": 2,
      "awayTeam": { "abbrev": "FLA" },
      "homeTeam": { "abbrev": "DET" }
    }
  ]
}
```

**Quirk:** `gameType: 2` = regular season (1 = preseason, 3 = playoffs,
observed convention, matches community docs). Filter on this to exclude
preseason/playoff games from v1 scope decisions later.

**Quirk found during Phase 1 pipeline-building, worth flagging loudly:**
finished *preseason* games (`gameType: 1`) in this same response report
`gameState: "FINAL"`, not `"OFF"` -- but finished *regular-season* games
report `"OFF"` (see 1.2 and the rest of this doc; every regular-season
probe game we pulled was `"OFF"`). Community docs mention `"FINAL"` as a
generic "finished" marker, which would be a reasonable assumption to
carry over, but it is NOT what real regular-season games report. The
pipeline's finished-game filter (`sources/nhl.list_finished_games`)
checks both `gameState == "OFF"` **and** `gameType == 2`, specifically so
a naive `gameState == "FINAL"` check doesn't either (a) silently exclude
every finished regular-season game, or (b) require trusting an
unconfirmed secondary state value. This is tested against real data in
`pipeline/tests/test_nhl_parsing.py` using fixtures built from two real
finished preseason games plus one real finished regular-season game.

### 1.2 Boxscore: `GET /v1/gamecenter/{gameId}/boxscore`

This is the single richest endpoint for our per-player-per-game table.
Confirmed fields on every skater (`playerByGameStats.{awayTeam,homeTeam}.
{forwards,defense}[]`):

```json
{
  "playerId": 8481523,
  "sweaterNumber": 17,
  "name": { "default": "K. Dach" },
  "position": "C",
  "goals": 0, "assists": 0, "points": 0, "plusMinus": -1, "pim": 0,
  "hits": 2, "powerPlayGoals": 0, "sog": 0,
  "faceoffWinningPctg": 0.375,
  "toi": "12:26", "blockedShots": 2, "shifts": 18,
  "giveaways": 1, "takeaways": 0
}
```

**Confirmed present:** goals, assists, points, +/-, PIM, hits, shots on
goal, faceoff %, **time on ice (per game, as `"MM:SS"` string)**, blocked
shots, shifts, giveaways, takeaways. This single endpoint gives us
everything the brief asked us to check for, for NHL skaters.

Goalie records (`playerByGameStats.{team}.goalies[]`) are separately
structured and include shots/saves split by strength, save %, decision
(`W`/`L`/`O` for OT/shootout no-decision), and TOI:

```json
{
  "evenStrengthShotsAgainst": "4/4", "savePctg": 1.0,
  "toi": "19:59", "starter": false, "decision": "O",
  "shotsAgainst": 4, "saves": 4
}
```

**Quirk:** `toi` is a plain `"MM:SS"` string, not seconds — the pipeline
must parse it. No per-period TOI breakdown (fine — we're not doing
deployment analysis).

**Quirk, confirmed against real live data during the owner's Phase 2
review (not visible in the trimmed fixtures, which happen to only
contain games where both dressed goalies actually played):** every
goalie *dressed* for the game appears in `goalies[]`, including a
backup who never left the bench for the entire game. A true
non-participant gets a row with all-zero stats and either `"toi":
"00:00"` or `toi` omitted entirely — `shotsAgainst: 0`, `saves: 0`,
`starter: false`, `decision: null`. Confirmed on a real two-goalie
Detroit roster: one goalie's season totals (from `goalie/summary`,
section 1.5) showed 18 games played, but his own per-game files
contained 29 entries — 11 of them his backup's zero-stat "dressed but
never played" rows getting counted as if he'd appeared. The pipeline
(`sources/nhl.py`'s `parse_boxscore`) now drops any goalie row with
`toi_seconds` falsy (zero or missing) before it reaches
`games/<id>.json` — a goalie who recorded zero TOI didn't play in that
game, full stop, regardless of why the API included him.

**Precautionary, NOT a confirmed quirk (checked during the owner's
Phase 2b review):** does the same "dressed but never actually took a
shift" situation ever happen for a *skater* (e.g. a healthy scratch, or
an in-game injury before a first shift)? We checked every fixture
boxscore and all 594 real DET skater-game rows ingested live so far
(2026-27 season) and found zero skaters with a zero/omitted `toi` —
every skater listed in `forwards[]`/`defense[]` had actually played.
That's expected (18 dressed skaters normally all take real shifts,
unlike a backup goalie who can dress and genuinely never touch the ice)
but not provably impossible, so `parse_boxscore` applies the identical
filter to skaters as a defense-in-depth measure, documented here so it's
clear this one is precautionary rather than something we've actually
observed going wrong.

### 1.3 Landing: `GET /v1/gamecenter/{gameId}/landing`

Adds a `summary` block (scoring plays, penalties, three stars) on top of
boxscore-level team/player info. **No shot-location or shot-attempt data
here** — that lives in play-by-play. Not needed for v1; boxscore alone
covers our stats.

### 1.4 Play-by-play: `GET /v1/gamecenter/{gameId}/play-by-play`

347 events for the probe game. Observed `typeDescKey` values: `faceoff`,
`hit`, `shot-on-goal`, `missed-shot`, `blocked-shot`, `giveaway`,
`takeaway`, `goal`, `penalty`, `delayed-penalty`, `stoppage`,
`period-start`, `period-end`, `game-end`, `shootout-complete`.

Shot events carry `x`/`y` ice coordinates:

```json
{
  "typeDescKey": "shot-on-goal",
  "details": { "xCoord": -83, "yCoord": -22, "zoneCode": "O",
               "shotType": "snap", "shootingPlayerId": 8479337 }
}
```

**Confirmed: shot location data exists** (so a future shot chart or xG
model is feasible later) but we don't need play-by-play for v1 — the
boxscore already has every v1 stat at game granularity, and this endpoint
is ~10x the payload size for no v1 benefit. Skip it for now.

### 1.5 League-wide skater/goalie season stats: `api.nhle.com/stats/rest`

Three report types matter to us, all under the same query shape:

```
GET https://api.nhle.com/stats/rest/en/skater/summary
GET https://api.nhle.com/stats/rest/en/skater/realtime
GET https://api.nhle.com/stats/rest/en/goalie/summary
  ?isAggregate=false&isGame=false&start=0&limit=100
  &sort=[{"property":"points","direction":"DESC"}]
  &cayenneExp=seasonId=20262027 and gameTypeId=2
```

(`sort` and `cayenneExp` must be URL-encoded.)

- **`skater/summary`**: goals, assists, points, +/-, PIM, shots, shooting
  %, faceoff %, PP/SH splits, TOI-per-game — one row per skater, **season
  totals to date** (we verified `gamesPlayed: 36` for McDavid on 2026-12-15,
  consistent with a season in progress — NOT a prior completed season).
  826 skaters league-wide this season.
- **`skater/realtime`**: hits, blocked shots, giveaways, takeaways,
  missed shots — **already provided as both raw totals and per-60 rates**
  (`hitsPer60`, `blockedShotsPer60`, etc.). This saves us from computing
  per-60 ourselves for these four stats at the league level.
- **`goalie/summary`**: wins/losses/OTL, save %, GAA, shutouts, TOI
  (seconds). 81 goalies league-wide this season.

**Quirk (important for cost/call-count planning):** the `limit` parameter
is **capped at 100 rows per call** regardless of what you request (we
asked for `limit=1000` and got exactly 100 back, with `total: 826`).
Getting the full league for `skater/summary` or `skater/realtime` requires
**9 paginated calls** (`start=0,100,200...`); `goalie/summary` fits in one
call (81 ≤ 100).

**Quirk (season ID gotcha):** `seasonId` is `<startYear><endYear>`
concatenated, e.g. `20262027` for 2026-27. Using last season's ID
(`20252026`) returns a *complete* 82-game season per player — easy to
mistake for "stats are stale" when actually you just queried the wrong
season. The pipeline must compute the current season ID from the current
date (roughly: NHL season starts in October, so season start year =
current year if month ≥ ~September, else current year − 1) — we will
cross-check this against the `currentSeason` field already returned by the
schedule endpoint (1.1) rather than hand-deriving it twice.

### 1.6 Per-player game log: `GET /v1/player/{playerId}/game-log/{season}/{gameType}`

Example: `https://api-web.nhle.com/v1/player/8481523/game-log/20262027/2`

Returns one row **per game already played this season** for that player
(31 rows for a DET forward as of 2026-12-12):

```json
{
  "gameId": 2026020521, "teamAbbrev": "DET", "gameDate": "2026-12-12",
  "goals": 0, "assists": 0, "points": 0, "plusMinus": -1,
  "shots": 0, "shifts": 18, "pim": 0, "toi": "12:26",
  "opponentAbbrev": "FLA"
}
```

**Quirk:** this endpoint does **not** include hits, blocked shots,
giveaways, or takeaways per game — only the boxscore does. Since our
rolling trend needs those same stats consistently, we'll build the
per-player-per-game table from **boxscores of each finished DET game**
(1.2) rather than mixing two sources. This game-log endpoint is a cheap
cross-check for points/TOI but isn't our primary ingestion path.

### 1.7 Roster: `GET /v1/roster/{TEAM}/current`

`https://api-web.nhle.com/v1/roster/DET/current` → `{forwards: [...14],
defensemen: [...7], goalies: [...4]}`, each with `id`, `positionCode`
(single letter: `C`/`L`/`R`/`D`/`G`), `sweaterNumber`, name, headshot URL
(we will not use the headshot — text-only per the non-affiliation/no-logo
rule). This is how we map player IDs to current roster + position for the
home page lines and for picking which players get a static page.

**Observed position codes across skater endpoints:** `C`, `L`, `R`, `D`
(summary/realtime), plus `G` for goalies (separate dataset). For "forward
vs. defense" peer grouping we treat `C`/`L`/`R` as forwards and `D` as
defense; goalies are always their own pool.

### 1.8 Per-player career history: same `stats/rest` reports, filtered by `playerId`

Same three report types as 1.5 (`skater/summary`, `skater/realtime`,
`goalie/summary`), but filtered by player instead of by season:

```
GET https://api.nhle.com/stats/rest/en/skater/summary
  ?isAggregate=false&isGame=false&start=0&limit=100
  &sort=[{"property":"seasonId","direction":"ASC"}]
  &cayenneExp=playerId=8481523 and gameTypeId=2
```

**Confirmed live 2026-12-16, three players, all three report types:**
filtering by `playerId` alone (no `seasonId`), with an explicit
`gameTypeId=2`, returns **one row per regular-season played, for every
season of that player's career, across every team they've ever played
for** — in a single call, no pagination needed. Checked against:

- Moritz Seider (8481581): 6 NHL rows (plus junior/Euro-league rows,
  which carry a different, non-NHL `leagueAbbrev` and are filtered out
  — see below).
- Kirby Dach (8481523): 8 rows, 2019-20 through 2026-27, three teams
  (CHI → MTL → DET). The mid-career trade season appears as **one row**
  with `teamAbbrevs: "MTL,DET"` and already-combined season totals — the
  API does the cross-team merge for us, same as it does for the
  league-wide season pull (1.5)'s `"MTL,DET"` quirk.
- Justin Faulk: 16 rows including a mid-career CAR→STL→DET trade,
  correctly combined the same way.
- John Gibson (goalie): 14 NHL goalie-season rows.
- Jacob Markstrom (goalie): 17 rows, 2010-11 through 2026-27, five team
  stints including a FLA → VAN → CGY → NJD → FLA round trip.
- Michal Postava (goalie): exactly 1 row — the in-progress 2026-27
  season. A genuine "no NHL history before this season" case.

**Quirk (`gameTypeId` default):** omitting `gameTypeId` entirely returned
identical rows/values to passing `gameTypeId=2` explicitly for every
player checked, suggesting regular-season-only is already the default —
but we pass `gameTypeId=2` explicitly rather than rely on that undocumented
behavior. A separate, much smaller set of rows comes back under
`gameTypeId=3` (playoffs); we never request that.

**Quirk (row cap, never observed to bind):** this is the same
100-row-per-call-capped endpoint as 1.5. A single player's entire
regular-season NHL career has never come close to 100 rows in anything
we've checked (a 17-season goalie is still well under it), so the
pipeline calls this once per player with no pagination — but it checks
`total` against the rows actually returned and flags it (`rows_truncated`)
rather than silently truncating a career if that assumption is ever wrong.

**Coverage check for the 4 ranked stats (points/60, shots/60,
hits+blocks/60, save_pct):** all four have full historical coverage via
these two reports — `skater/summary` gives points/shots/TOI,
`skater/realtime` gives hits/blocked shots, `goalie/summary` gives
shots-against/saves/TOI. Nothing drops from the career-baseline stat menu.

**What's *not* covered:** the player `landing` endpoint's own
`seasonTotals` array (1.3) looks like a tempting single-call alternative
for career history, but it lacks hits, blocked shots, giveaways, and
takeaways entirely — fine for points/shots, useless for activity stats.
We use `stats/rest` instead for this reason, even though it costs two
calls per skater instead of one.

### 1.9 `api.nhle.com/stats/rest` rejected our requests, 2026-12-17 — league-wide shape: ROOT CAUSE CONFIRMED AND FIXED; career (playerId-filtered) shape: still broken, different cause

**Status as of this writing:**
- **League-wide query (no `playerId` filter — what `peers.py` uses):
  root cause confirmed, fix confirmed live, implemented in
  `sources/nhl.py` (`build_league_stats_page_url`).** See 1.9.2.
- **Career-history query (`playerId`-filtered — what
  `metrics/career.py` uses): still broken, root cause NOT found.** The
  one fix that resolved the league-wide shape does not resolve this
  one. See 1.9.3. `sources/nhl.py`'s `build_player_stats_url` currently
  reverts to the pre-2026-12-17 shape (no season filter at all) with
  only the confirmed encoding fix applied, which is **not itself
  confirmed working** — it's a best-effort that avoids combinations
  already proven broken, not a verified fix.

#### 1.9.1 First-round bisection (root cause not yet known at this point)

Sections 1.5 and 1.8 above were confirmed live on 2026-12-15/16. On
2026-12-17, every query this pipeline sends to
`api.nhle.com/stats/rest/en/{skater/summary,skater/realtime,goalie/summary}`
started returning **HTTP 400** with a small, structured
`{"message": "Unsupported request (<CODE>)"}` body — including the
*exact* previously-working query from 1.5, replayed byte-for-byte via
`requests` (not hand-built), with the project's real User-Agent. This
is NOT a WAF block or a generic parse failure: the response is a clean,
small JSON body served directly by the backend (no Cloudflare challenge
page, normal security headers, `cf-cache-status: BYPASS`), and the
`<CODE>` in the message changes in a way that tracks exactly what we
sent — strong evidence this is deliberate, code-level validation on
NHL's side, not an outage.

**Bisection performed (18 live calls, 1 req/sec, `api.nhle.com` host
only — `api-web.nhle.com`, used for boxscores/schedule/landing, is
unaffected and confirmed still working during the same session):**

| # | Query shape (cayenneExp unless noted) | Result |
|---|---|---|
| 1 | Exact 1.5 query, replayed via `requests` | 400 `(SEASON)` |
| 2 | `seasonId=20262027` alone (no isAggregate/isGame/sort/start) | 400 `(SEASON)` |
| 3–6 | Same, adding `isAggregate`, `isGame`, `sort`, `start` one at a time | 400 `(SEASON)` every time |
| 7 | Full shape restored (= #1 again) | 400 `(SEASON)` |
| 8 | `playerId=8481523` alone (no `gameTypeId`) | 400 `(GAME_OR_PLAYER_ID)` |
| 9 | Exact 1.8 query (`playerId=... and gameTypeId=2`), replayed | 400 `(GAME_OR_PLAYER_ID)` |
| 10 | #1's shape against a *prior, completed* season (`20252026`) | 400 `(SEASON)` |
| 11 | #1's shape against `goalie/summary` instead of `skater/summary` | 400 `(SEASON)` |
| 12 | Range form: `seasonId<=20262027 and seasonId>=20262027` | 400 `(CANONICAL_ORDER)` |
| 13 | `seasonId=20022003` (a 20+ year old, unambiguous season) | 400 `(SEASON)` |
| 14 | `seasonId` as a **top-level query param**, not inside `cayenneExp` | 400 `(MISSING_RANGE)` |
| 15 | Quoted value: `seasonId="20262027"` | 400 `(SEASON)` |
| 16 | Parenthesized: `(seasonId=20262027 and gameTypeId=2)` | 400 `(SEASON)` |
| 17 | Speculative `gameDate>=2026-10-01 and gameDate<=2026-12-17` range | 400 `(GAME_DATE)` |
| 18 | #1 replayed again, ~17s and 16 other calls later | 400 `(SEASON)` — **not transient** |

**What this does and doesn't tell us:**

- Every shape that includes a `seasonId` equality — any value, any
  season, quoted or not, with or without parens — fails with the exact
  same `(SEASON)` code. This isn't about which season was requested.
- Moving `seasonId` out of `cayenneExp` into a top-level param changes
  the error to `(MISSING_RANGE)` — a genuinely new, different code,
  suggesting the backend now expects **some** range-shaped filter it
  isn't getting, but our one guess at what that might be (`gameDate`
  range) produced yet another new code (`(GAME_DATE)`), not success.
- A `playerId`-only filter (no `seasonId` at all — the shape 1.8's
  career-history pull depends on) fails differently
  (`GAME_OR_PLAYER_ID`), so this is not isolated to the season-filtered
  query peers.py uses — **both of this pipeline's query shapes against
  this host are currently broken**, for what look like two distinct
  (but related) reasons.
- This broke *something* server-side between 2026-12-15/16 (last
  confirmed-good) and 2026-12-17 (first observed failure) — a roughly
  1–2 day window. The specific, varying error codes read like real
  validation logic, not a crash — possibly a backend library upgrade
  that tightened `cayenneExp` parsing, or a deliberate new requirement
  we haven't found the correct shape for.

#### 1.9.2 League-wide shape: root cause confirmed, fix confirmed live

The owner captured a real, working request from nhl.com's own stats
pages (its frontend calling the same backend) and decoded it. Replaying
it exactly — via a hand-built URL, NOT via `requests`' `params=` dict —
returned **HTTP 200** with real league data. Two things were different
from everything tried in 1.9.1, confirmed by changing them one at a
time:

1. **Byte-level query encoding.** `requests`' `params=` encodes a space
   as `+` (the `application/x-www-form-urlencoded` convention, used for
   form bodies). This backend now requires `%20` (the
   `encodeURIComponent`/browser convention) in the query string — the
   *exact same* `cayenneExp` clauses, `+`-encoded, were rejected;
   `%20`-encoded, accepted. `sort`'s JSON also had to be **compact** (no
   spaces from `json.dumps`'s default separators) in the one call that
   first succeeded — we did not retry encoding-fix-alone vs.
   compact-JSON-alone separately, so we can't say for certain only one
   of the two was load-bearing, but both together are confirmed
   sufficient.
2. **`seasonId=<X>` (an equality) → `seasonId<=<X> and seasonId>=<X>`**
   (a range that happens to pin one season). This was already suspected
   from 1.9.1's bisection (every equality failed `(SEASON)` regardless
   of value); the captured request confirms it's the range form, not
   the equality, that the backend now expects.

Clause order also matters (`gameTypeId` first, then the season range,
`<=` before `>=`) — a bare reorder of the same clauses was rejected in
1.9.1 with a distinct `(CANONICAL_ORDER)` error, and the captured
request uses this exact order.

**Fixed, implemented, confirmed live via the contract canary**
(`wingdex-pipeline canary --source live`, 2026-12-17): `skater_summary_league_wide`,
`skater_realtime_league_wide`, and `goalie_summary_league_wide` all pass. Implemented
in `sources/nhl.py`'s `build_league_stats_page_url` (used by
`_fetch_stats_page`, which `peers.py` depends on via `get_skater_summary_rows` etc.)
— see its docstring and the `LEAGUE_SORT_KEYS` module comment for the
full reasoning, and `tests/test_nhl_query_builder.py`'s golden test
(`TestBuildLeagueStatsPageUrl`) for a byte-for-byte regression check
against the exact confirmed-working URL.

**Not independently re-verified:** `limit=100` (what production code
actually requests, to minimize call count under the API's
capped-at-100-per-call behavior — see 1.5) vs. `limit=50` (what the
captured request, and our live confirmation, actually used). No error
code in either investigation round was ever about `limit`'s value, and
100 was accepted pre-breakage, so this is treated as low-risk — but it
is genuinely untested at the exact value production uses, post-fix.

#### 1.9.3 Career (playerId-filtered) shape: still broken, confirmed NOT the same fix

The league-wide fix does not carry over. Three playerId-filtered shapes
were tried live, all with the confirmed-correct `%20`/compact-JSON
encoding:

| Shape | Result |
|---|---|
| `gameTypeId=2 and seasonId<=20262027 and seasonId>=19171918 and playerId=8481523` (season range, playerId last) | 400 `(GAME_OR_PLAYER_ID)` |
| `playerId=8481523 and gameTypeId=2 and seasonId<=20262027 and seasonId>=19171918` (season range, playerId first) | 400 `(GAME_OR_PLAYER_ID)` |
| `playerId=8481523 and gameTypeId=2` (no season filter at all — the pre-2026-12-17 working shape, just with corrected encoding) | 400 `(GAME_OR_PLAYER_ID)`, confirmed via the contract canary |

So: adding a season range doesn't fix it (in either clause order), and
neither does removing the season range entirely while keeping the
corrected encoding — `playerId`-filtered queries against this host
appear to be broken for a reason independent of both things that fixed
the league-wide shape. Root cause not found. `sources/nhl.py`'s
`build_player_stats_url` currently uses the third shape (closest to
the historically-working one) as a best-effort default, clearly marked
unconfirmed in its own docstring — **do not treat it as fixed.**

**Natural next step, not yet tried:** reverse-engineer a real
playerId-filtered request from nhl.com's own player-page network calls
(the same technique that resolved 1.9.2), since its frontend surely
still works against this same backend for an individual player's page.

**Impact:**

- **`peers.py`'s league-wide peer-table refresh now works again
  against `--source live`** (fix confirmed above).
- **`metrics/career.py`'s per-player career-baseline fetch is still
  broken against live** — any player without an already-written
  `data/nhl/career/<season>/<id>.json` file will fail to get one until
  1.9.3 is resolved. Per the "fail closed" contract (README "Nightly
  automation and deployment"), this means a nightly run for a brand-new
  player currently fails closed rather than silently skipping just that
  player's career baseline — see `metrics/player_metrics.py`'s call to
  `ensure_career_baselines`, which runs before any player doc is
  written.
- **Unaffected:** `api-web.nhle.com` (boxscores, team schedule, player
  landing, game log) — per-game ingestion of already-played games keeps
  working fine against live data.
- **Unaffected:** everything that runs against committed fixtures
  (`--source fixtures`) — the entire test suite is offline and does not
  depend on either host being reachable at all.

**Mitigation already in place, independent of a fix:** both `peers.py`
and `metrics/career.py` validate a document fully before writing it, and
never write anything until every fetch for that document succeeds — so
this failure mode, however 1.9.3 resolves, cannot corrupt or half-update
already-published data. See the README's "Nightly automation and
deployment" section for the full fail-closed contract, and
`contract_canary.py` / `wingdex-pipeline canary` for an on-demand tool
that now checks the league-wide and career shapes **separately**, per
report type, so a future regression in either one is immediately
identifiable (and so this document's "league-wide fixed, career still
broken" split stays visible at a glance, not just in test output).

---

## 2. PWHL / HockeyTech (LeagueStat) feed

Base URL: `https://lscluster.hockeytech.com/feed/index.php`. Two
query parameters are required on every call: `key=446521baf8c38984` and
`client_code=pwhl` (both unofficial, publicly embedded in the PWHL's own
site — not a secret we're exposing).

**Quirk affecting every endpoint:** responses are **JSONP-wrapped**, not
raw JSON — the body is `(` + JSON + `)`. The pipeline must strip the outer
parens before parsing, even though no `callback=` param was passed.

### 2.1 Season list: `?feed=modulekit&view=seasons`

Confirms current season IDs **without guessing**:

```json
{ "season_id": "11", "season_name": "2026-27 Regular Season",
  "start_date": "2026-12-04", "end_date": "2027-04-19" }
```

Season IDs are small sequential integers, not year-encoded (unlike NHL).
`season_id=11` = 2026-27 regular season, `10` = 2026-27 preseason, `9` =
2026 playoffs, `8` = 2025-26 regular season. **The mapping must be looked
up each run, not hardcoded** — a new season_id appears every few months
and preseason/playoffs interleave with regular season numerically.

### 2.2 Teams: `?feed=modulekit&view=teamsbyseason&season_id=11`

Detroit Clutch = `team_id=10` this season. Team IDs appear stable
season-to-season (not reissued), but we'll still resolve by name each run
rather than hardcoding, since PWHL has added expansion teams before.

### 2.3 Team schedule: `?feed=statviewfeed&view=schedule&team=10&season=11&month=-1`

Each row is split into `row` (display data) and `prop` (link data,
including the real `game_id` under `prop.game_center.gameLink` — the
`row.game_id` field also has it directly). Finished games show numeric
scores; future games show `"-"` and a start time string.

### 2.4 Game summary (boxscore-equivalent): `?feed=gc&tab=gamesummary&game_id=373`

Nested under `GC.Gamesummary`. Per-skater lineup rows
(`home_team_lineup.players[]` / `visitor_team_lineup.players[]`):

```json
{
  "first_name": "Cayla", "last_name": "Barnes", "position_str": "RD",
  "goals": 0, "assists": 1, "plusminus": 0, "pim": 0,
  "faceoff_wins": "0", "faceoff_attempts": "0",
  "hits": "0", "shots": "2", "shots_on": "1",
  "power_play_goals": 0, "short_handed_goals": 0,
  "shots_blocked_by_player": "1"
}
```

**Confirmed present for PWHL skaters, per game:** goals, assists, +/-,
PIM, hits, shots/shots-on-goal, faceoff attempts/wins, PP/SH goals, shots
blocked **by** this player (shot-blocking, i.e. defensive blocks).

**Confirmed absent for PWHL skaters, per game — this is the key gap vs.
NHL:**
- **No time on ice per skater.** Goalie records *do* carry TOI
  (`"seconds": 3600, "time": "60:00"`), but skater rows have no TOI field
  at all, in this game or in the play-by-play feed. This blocks any
  per-60 skater rate stat at the game level for PWHL in v1.
- **No giveaways, no takeaways**, anywhere — not in the game summary, and
  not as an event type in play-by-play (see 2.5). Confirmed missing, not
  just unused.

Goalie rows (`home_team_lineup.goalies[]`) are rich: TOI, shots
against, goals against, saves, decision context.

### 2.5 Play-by-play (verbose): `?feed=gc&tab=pxpverbose&game_id=373`

140 events for the probe game. **Observed event vocabulary, in full:**
`goal`, `shot`, `blocked_shot`, `hit`, `faceoff`, `penalty`,
`goalie_change`. **`giveaway` and `takeaway` are not in this list** —
corroborates 2.4; the PWHL feed simply does not track these.

Shot/goal/block/hit events **do** carry `x_location`/`y_location` ice
coordinates, same idea as NHL's play-by-play, plus shot type and a
"quality" descriptor (`shot_quality_description`, e.g. "Non quality on
net") that NHL's feed doesn't expose. Not used in v1 (out of scope: shot
location/xG), but confirmed available for later.

### 2.6 League-wide skater season stats: `?feed=statviewfeed&view=players&season=11&team=all&position=skaters&limit=500`

```json
{
  "name": "Danielle Serdachny", "position": "RW", "team_code": "SEA",
  "games_played": "3", "goals": "1", "assists": "6", "points": "7",
  "shots": "9", "hits": "4", "shots_blocked_by_player": "0",
  "ice_time_minutes_seconds": "49:53", "ice_time_per_game_avg": "16:37",
  "hits_per_game_avg": "1.33", "plus_minus": "1",
  "faceoff_attempts": "4", "faceoff_wins": "2", "faceoff_pct": "50.0"
}
```

**Important nuance:** season-aggregate TOI **is** available
(`ice_time_minutes_seconds`, `ice_time_per_game_avg`) even though
*per-game* skater TOI is not. So we can rank "average TOI/game this
season" against peers, we just can't build a game-by-game TOI trend line
for PWHL skaters.

**Quirk:** default page size is only 20 rows; `limit=500` returns all 243
skaters league-wide in a single call — no pagination needed (nicer than
NHL's hard 100-row cap). Observed position codes: `C`, `LW`, `RW` (forwards),
`LD`, `RD` (defense) — note PWHL encodes handedness into the position
string, unlike NHL's single-letter codes.

### 2.7 League-wide goalie season stats: same endpoint, `position=goalies`

16 goalies league-wide, one call, fields: `minutes_played`, `saves`,
`shots`, `save_percentage`, `goals_against`, `goals_against_average`,
`shutouts`, `wins`/`losses`/`ot_losses`.

### 2.8 No per-player game-log endpoint found

Unlike NHL's `/v1/player/{id}/game-log/...`, we found no equivalent
single-call "all games for this player" endpoint in the PWHL feed during
this probe (community reference doesn't list one either). Per-player game
history will have to come from pulling each finished Clutch game's
`gamesummary` and extracting that player's row — same approach as NHL,
just without a shortcut. Not a blocker since Clutch pipeline work is
explicitly out of scope beyond this probe.

---

## 3. Direct comparison: what each league actually gives us

| Stat (per game, skater) | NHL | PWHL |
|---|---|---|
| Goals / assists / points | yes | yes |
| +/- | yes | yes |
| PIM | yes | yes |
| Shots on goal | yes | yes (`shots`, `shots_on`) |
| Hits | yes | yes |
| Blocked shots (by player) | yes | yes |
| Giveaways | yes | **no** |
| Takeaways | yes | **no** |
| Faceoff % | yes | yes |
| **Time on ice (per game)** | **yes** | **no (skaters)** — goalies only |
| TOI (season aggregate) | yes | yes |
| Shot location (x/y) | yes (play-by-play) | yes (play-by-play) |

This means **the v1 stat set cannot be identical across leagues** if we
want every stat to use real data — PWHL skaters have no per-game TOI, so
no PWHL skater per-60 rate stat is possible at game granularity this
season. Per-game stats (points, shots, hits, blocks) and season-aggregate
TOI-based rates are fine for both. This is exactly why the brief scoped
Phase 0's PWHL work to "probe only" — the Clutch pipeline needs a slightly
different stat menu, which is a Phase-whenever-we-get-to-it decision, not
a v1 blocker since v1 ships Red Wings only.

---

## 4. Rate-limiting / politeness notes

- Every request in this probe used `User-Agent: wingdex-fan-analytics/0.1
  (+https://github.com/; contact: repo-owner)` (replace with the real repo
  URL once public) and was spaced at least 1 second apart.
- Neither API returned rate-limit headers or 429s during this probe (low
  volume: ~20 calls total). We don't know their actual limits since
  they're undocumented — the nightly pipeline should still rate-limit
  itself (e.g. 1 req/sec) and cache aggressively, treating both as
  "be a good guest," not "no limit observed."
- `api-web.nhle.com` 307-redirects some calls; always follow redirects
  (`curl -L` / `requests` default / explicit in whatever HTTP client we
  pick).
- PWHL responses are JSONP-style (leading `(`, trailing `)`) on every
  endpoint we tried — always strip before parsing, every call, not just
  some.
