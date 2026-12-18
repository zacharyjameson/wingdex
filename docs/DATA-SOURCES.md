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

#### 1.9.3 Career (playerId-filtered) shape: RESOLVED 2026-12-18 — the fix is a NAME filter, not a playerId filter

**Status: FIXED and implemented.** `playerId`-filtered career queries
are not fixable — three shapes were tried live (season range either
side of `playerId`, and no season filter at all), all 400
`(GAME_OR_PLAYER_ID)`, root cause never found. The working replacement,
confirmed live across three separate investigation rounds on
2026-12-18, filters by the player's NAME instead, with `isAggregate=
true` so the API pre-sums every matching season (and team) into one row
server-side. Implemented in `sources/nhl.py`'s
`build_name_filtered_career_url`, consumed by `metrics/career.py`.

**Round 1 — exact-equality name filter: still broken, new error code.**
`skaterFullName="Kirby Dach"` / `goalieFullName="John Gibson"` (exact
quoted-string equality, `isAggregate=true`, season range
`seasonId<=20252026 and seasonId>=19171918`) were tried for: a veteran
skater, a veteran goalie, and a player assumed to be a rookie. **Every
one failed identically: 400 `(VALUE)`** — a code never seen in any
earlier bisection round. Since this happened for both `skaterFullName`
(a field confirmed real) and `goalieFullName`, and regardless of season
bounds, the `(VALUE)` error was clearly about the exact-equality
operator on a text field, not a wrong field name or a bad bound.
Separately, the `api-web.nhle.com/v1/player/{id}/landing` endpoint was
confirmed live in this round (not previously used anywhere in this
codebase) — its `seasonTotals` array, summed for Kirby Dach's prior
seasons (`leagueAbbrev=="NHL"`, `gameTypeId==2`, through 20252026),
matched the already-on-disk career baseline EXACTLY: games 306, points
136, shots 484. Total TOI (`avgToi × gamesPlayed`, summed per season)
came to 300,471s vs. the baseline's 300,474s — a 3-second difference
over a 300k+-second total, i.e. `MM:SS`-rounding noise, confirming
`timeOnIcePerGame` is a per-game average and `total = average ×
gamesPlayed` holds.

**Round 2 — owner-captured real request reveals the actual operator,
reveals a new ordering rule.** The owner captured a real, working
request from nhl.com's own goalie-search frontend (devtools network
tab, searching "Daniil Tarasov"):
`cayenneExp=gameTypeId=2 and goalieFullName likeIgnoreCase
"%Daniil Tarasov%" and seasonId<=20262027 and seasonId>=19171918`. The
real operator is `likeIgnoreCase "%name%"` — a case-insensitive,
wildcard-wrapped **substring** match, not `=` exact equality — and the
`19171918` lower bound (rejected nowhere in this capture) is fine.
Replaying this shape for `skater/summary` (Lucas Raymond, same
`likeIgnoreCase` operator, name clause placed BEFORE the season range —
mirroring the goalie capture's clause order) got a NEW, different
error: **400 `(CANONICAL_ORDER)`**. Progress: no more `(VALUE)` — the
operator itself is right — but clause *order* matters and differs by
report.

**Round 3 — canonical order confirmed: alphabetical by field name.**
Hypothesis: cayenneExp clauses must be sorted alphabetically by field
name, and `goalieFullName` (`go`) sorts BEFORE `seasonId` (`se`) while
`skaterFullName` (`sk`) sorts AFTER it — explaining why the goalie
capture's order (name before season) is correct for goalies but wrong
for skaters. Confirmed live: reordering to `gameTypeId → seasonId<= →
seasonId>= → skaterFullName likeIgnoreCase "%name%"` for Lucas Raymond
(`skater/summary`) returned **200**, one row, matching the known
on-disk baseline exactly (games 400, points 330, shots 846) and giving
an EXACT TOI cross-check this time: `timeOnIcePerGame (1091.19) ×
gamesPlayed (400) = 436,476.0`, identical to the on-disk
`prior_toi_seconds: 436476` to the decimal. The same canonical-order
rule, applied to `skater/realtime` (same player) and `goalie/summary`
(John Gibson, canonical order `gameTypeId → goalieFullName
likeIgnoreCase "%name%" → seasonId<= → seasonId>=`, matching the
original Tarasov capture), also returned 200 with correct data. This is
a general rule (`sources/nhl.py`'s `_sort_cayenne_clauses`: sort every
clause alphabetically by field name, stable so the two `seasonId`
clauses keep `<=` before `>=`), not two hardcoded per-report strings.

**Update 2026-12-18 — genuinely empty response for a true rookie, now
confirmed live, plus the remaining backfill.** The 2026-12-17 round
left this open (see the strikethrough-equivalent note below, kept for
history): Axel Sandin-Pellikka and Nate Danielson, both guessed to be
zero-prior-season rookies, turned out to have 68 and 28 prior games —
a wrong assumption about those two specific players, not an API
failure or a gap in the `no_prior_seasons` code path. This round
(budget: 15 live calls, spent 11) closed out the two things that round
left pending:

1. **`no_prior_seasons` verified against a second, independent
   endpoint for all 3 remaining DET roster players carrying that
   status** (William Wallinder, Anton Johansson, Michal Postava) —
   `api-web.nhle.com/v1/player/{id}/landing`'s `seasonTotals` array,
   not the name-filtered `stats/rest` query the status itself is
   computed from. All three: zero rows with `leagueAbbrev=="NHL" and
   gameTypeId==2` before season `20262027` — every prior-season row is
   a non-NHL league (SHL, AHL, various Swedish/Czech junior leagues).
   `no_prior_seasons` is correct for all three; this was NOT a
   name-filter miss (contrast with Sandin-Pellikka/Danielson below,
   where the miss was in the OWNER's assumption, not the code — the
   name-filtered query was never even run for them in the prior round,
   since nobody expected them to need it).
2. **Backfilled the 4 DET roster players never fetched** (budget
   cutoff in the 2026-12-17 round): Nate Danielson, Axel
   Sandin-Pellikka, Emmitt Finnie, Michael Brandsegg-Nygård — all 4
   via the name-filtered `skater/summary` + `skater/realtime` query
   above, 2 calls each, all 4 fetched cleanly (zero
   `NameFilterMismatchError`s, zero operational failures). Results:
   Danielson 28 prior games, Sandin-Pellikka 68, Brandsegg-Nygård 14 —
   all three below `CAREER_MIN_PRIOR_GAMES` (82), so `status:
   "not_enough_career_data"`, same bucket as the two existing low-GP
   players already on disk (8481077, 8482802). Finnie: exactly 82 prior
   games — clears the floor, `status: "ok"`. All 30 DET roster players
   now have a career baseline file (was 26/30).

Call accounting for this round: 3 (landing lookups) + 4×2 (skater
summary/realtime backfill) = 11 of the 15-call budget. `peers.py`/
`ingest.py` were not touched — this round only ever called
`api-web.../player/{id}/landing` and the two name-filtered `stats/rest`
reports, both already-confirmed shapes; no new endpoint shape risk
introduced.

**Final confirmed shape, both report families:**

| Role | Name field | Canonical clause order |
|---|---|---|
| Skater (`skater/summary`, `skater/realtime`) | `skaterFullName` | `gameTypeId` → `seasonId<=` → `seasonId>=` → `skaterFullName likeIgnoreCase "%name%"` |
| Goalie (`goalie/summary`) | `goalieFullName` | `gameTypeId` → `goalieFullName likeIgnoreCase "%name%"` → `seasonId<=` → `seasonId>=` |

Every clause alphabetical by field name (`gameTypeId` < `goalieFullName`
< `seasonId` < `skaterFullName`). `isAggregate=true`, `limit=50` (the
exact value confirmed live, not `STATS_PAGE_SIZE`/100 — see
`build_name_filtered_career_url`'s docstring). Season bounds: lower
`19171918` (the first-ever NHL season, confirmed accepted — see
`CAREER_SEASON_LO`), upper = the season immediately before
`current_season` (`previous_season_id`), never the in-progress season
itself.

**The real, ongoing risk this shape introduces, not a solved problem:**
`likeIgnoreCase "%name%"` is a substring match on a field that is NOT
guaranteed unique. Every fetch's result is matched back against the
requested `playerId` before being trusted
(`metrics/career.py`'s `_matching_rows`) — a non-empty response whose
rows don't contain the target `playerId` at all is treated as a
non-blocking fetch failure (`NameFilterMismatchError`, same circuit-
breaker accounting as any other operational failure), never silently
accepted as "close enough." See the README's "name-filter risk" note.

**Impact:**

- **`metrics/career.py`'s per-player career-baseline fetch now works
  against `--source live`** — implemented, tested, and backfilled for
  the full DET roster on 2026-12-18 (see the backfill run log below).
- **Schema change (schema_version 7):** `prior_seasons_included` is now
  the `[season_lo, season_hi]` query bound, not an enumerated list of
  seasons actually played — the aggregate fetch no longer sees
  individual seasons. See `schema_version.py` and
  `career_baseline.schema.json`. No migration bridge was added for 6 ->
  7 (see `migrations.py`'s module docstring) — since the endpoint is no
  longer broken, every old file is simply refetched fresh.
- **`peers.py`'s league-wide peer-table refresh** was already fixed in
  1.9.2 and is unaffected by any of this.
- **Unaffected:** `api-web.nhle.com` (boxscores, team schedule, game
  log) — per-game ingestion keeps working fine against live data. The
  player **landing** endpoint (`/v1/player/{id}/landing`) was newly used
  (round 1, above) purely as an independent cross-check, not wired into
  any production fetch path.
- **Unaffected:** everything that runs against committed fixtures
  (`--source fixtures`) — the entire test suite is offline and does not
  depend on either host being reachable at all.

**Mitigation already in place, independent of this fix:** both
`peers.py` and `metrics/career.py` validate a document fully before
writing it, and never write anything until every fetch for that
document succeeds — so this failure mode (now resolved) could never
have corrupted or half-updated already-published data even while it was
broken. See `docs/ROADMAP.md`'s "Nightly automation and deployment"
section for the full fail-closed contract, and `contract_canary.py` /
`wingdex-pipeline canary` for an on-demand tool that checks the
league-wide and career shapes **separately**, per report type, and now
also asserts the career checks' response actually matches the requested
`playerId` (`check_player_id_match`) — the real risk this shape
introduced that a playerId-filtered query never had.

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

### 2.9 Follow-up probe, 2026-12-17 — current-state capability matrix

Second, read-only probe (6 live calls: `seasons`, `teamsbyseason`,
Clutch `schedule`, league skaters, league goalies, plus reconfirming
`gamesummary` for game_id=373 which 2.4 already used — that game is one
of the two Clutch games finished so far this season, so 2.4's example
turns out to already be current-season-live, not stale). 1 req/sec,
honest User-Agent, no retries needed. Plus two public web searches (no
site scraping) on HockeyTech/PWHL terms — see 2.9.4.

**2.9.1 Per-game stats available (confirmed again, unchanged from 2.4–2.7):**

| | Skater, per game | Goalie, per game |
|---|---|---|
| Goals/assists/points | yes | n/a |
| +/-, PIM | yes | n/a |
| Shots / shots on goal | yes | n/a (shots *against* instead) |
| Hits, blocked shots (by player) | yes | n/a |
| Faceoff attempts/wins | yes | n/a |
| **TOI** | **no** | **yes** (`seconds`, `time`) |
| Giveaways/takeaways | **no** (confirmed absent, not just unused) | n/a |
| Decision / shots against / saves / GA | n/a | yes |

Season-aggregate TOI per skater: **yes** (`ice_time_minutes_seconds`,
`ice_time_per_game_avg` on the league skater-stats endpoint). This is
the same finding as 2.6, reconfirmed live today.

**2.9.2 Last-10 per-game trend feasibility, stat by stat:**

- **Feasible now** (per-game count exists, no TOI needed): points,
  goals, assists, shots on goal, hits, blocked shots, PIM, +/-. A
  rolling last-10 window of any of these is a straight sum/count over
  the last 10 `gamesummary` pulls for that player — same mechanism the
  NHL pipeline already uses, just without TOI as an input.
- **Season-level only, not a per-game trend:** any *per-60* rate
  (points/60, shots/60, hits/60, blocked-shots/60). These need a TOI
  denominator; PWHL only has that at the season-aggregate level, so you
  can rank "per-60 production this season" but cannot build a
  game-by-game per-60 rolling line the way the NHL trend chart does.
  This was already called out in section 3's table below — today's
  probe just reconfirms it against the live 2026-27 season rather than
  last season's data.
- **Not feasible at all:** anything keyed on giveaways/takeaways (the
  `giveaway_takeaway_diff` stat has no PWHL equivalent, full stop — the
  underlying events don't exist in this feed).

**2.9.3 League size and games played right now (2026-12-17, season_id=11,
"2026-27 Regular Season", started 2026-12-04):**

- **244 skaters** league-wide, by position: C 55, LW 52, RW 48, LD 47,
  RD 41, plus 1 row tagged just `F` (ambiguous/no handedness recorded).
  Note PWHL position codes bake in handedness (`LD`/`RD`, `LW`/`RW`),
  unlike NHL's single-letter `D`/`L`/`R`/`C` — `config/leagues.json`'s
  `pwhl.position_groups` already accounts for this correctly.
- **17 goalies** league-wide.
- Games played so far ranges **1–4** per player, league-wide — this is
  a brand-new season (13 days old). Any percentile rank built on this
  pool today would be extremely small-sample; the site's own "small
  sample" labeling convention would need to lean on harder for PWHL
  for weeks yet, not a Phase-0 concern but worth remembering if/when
  this becomes real.
- **Detroit Clutch: 30 games scheduled this regular season, 2 finished**
  so far (Sun Dec 6 at Vegas, loss 4–5 OT; Sat Dec 12 vs. New York, win
  3–2 — game_id 373, the same game 2.4 already documents). 12 teams in
  the league this season (expansion since the league's 2023-24 launch
  with 6 teams: Boston, Minnesota, Montréal, New York, Ottawa, Toronto
  were original; Seattle, Vancouver joined 2024; San Jose, Vegas appear
  new this season alongside Detroit).

**2.9.4 Terms / rate limits observed:**

- No 429s, no rate-limit headers, same as the original probe (now ~26
  calls total across both probes, still well under anything that's
  ever triggered a response). Still undocumented and unofficial — treat
  as "be a good guest," not "no limit exists."
- **One concrete, load-bearing finding this probe turned up:** the
  `teamsbyseason` response carries a `Copyright` block verbatim in every
  call: `"required_copyright": "Official statistics provided by
  Professional Women's Hockey League"`, `"required_link":
  "http://leaguestat.com"`, `"powered_by": "Powered by HockeyTech.com"`
  with its own required link. If this feed is ever used for a real
  PWHL feature (not just this probe), that attribution should go
  somewhere on the page — it's the one explicit, self-declared
  condition the feed itself states, as opposed to us inferring a term.
- Public web search found no published HockeyTech/leaguestat.com API
  terms of service, and no PWHL site-wide terms of use covering stats
  reuse specifically (searched directly, did not scrape either site).
  The PWHL's media-credential rules do bar commercial use of team/league
  **logos** and game video/photos without written consent — consistent
  with, not news to, this project's existing no-logos policy. Bottom
  line: **still genuinely unofficial and undocumented** on the
  statistics-reuse question specifically; the self-declared copyright
  notice above is the only concrete signal found, not a substitute for
  real legal terms.

**2.9.5 `config/leagues.json` stat-menu carryover, entry by entry:**

(`config/leagues.json`'s `pwhl.capabilities` block already encodes the
right yes/no answers — this cross-references today's live reconfirmation
against each NHL `stat_definitions` entry specifically, since the user
asked stat-by-stat. Not a code change — a design note for when this
stops being probe-only.)

| NHL stat | Carries over? |
|---|---|
| `points_per_game`, `shots_per_game`, `hits_per_game`, `blocked_shots_per_game` | **Yes, as-is.** Every input is a raw per-game count PWHL's `gamesummary` already has. |
| `points_per_60`, `shots_per_60`, `hits_per_60`, `blocked_shots_per_60` | **Reduced.** Computable only as a *season* rate (using season-aggregate TOI), never as a last-10 rolling trend. The NHL `_min_sample_reuse_note` design choice (one TOI-seconds floor shared by every per-game *and* per-60 skater stat) does not transfer: PWHL has no per-game skater TOI to build that floor from at all. A PWHL skater qualification floor would need a different basis (most likely games-played, since that's always known), which is a new `min_sample` key, not a reuse of `skater_toi_seconds`. |
| `giveaway_takeaway_diff` | **Cannot work.** Confirmed absent from both the box score and the play-by-play event vocabulary (2.4, 2.5, reconfirmed 2.9.1) — not a reduced version, no PWHL version at all. |
| `save_pct`, `gaa` | **Yes, as-is.** PWHL goalie rows carry real TOI, shots, saves, GA — same shape NHL goalie stats already assume. |
| Style labels `offensive_menace`, `offensive_minded`, `offensive_black_hole`, `defense_first`, `just_punching_things` | **Reduced to season-level.** All key off per-60 ranks or TOI-based role context; same TOI-aggregate-only caveat as above. |
| Style labels `cardio_merchant`, `under_the_radar` | **Reduced.** Both gate on "regular/limited ice time for position" — only a season-average TOI proxy is available, not true per-game role context. |
| Style label `defensive_black_hole` | **Actually carries over better than expected.** Its real inputs are last-10 box-score activity (offense/hits/blocks, all per-game-available) plus last-10 **plus/minus**, which PWHL *does* carry per skater per game (confirmed 2.4: `"plusminus"`). No TOI dependency in this one's actual definition. |
| Style label `balanced_presence` | **Yes, as-is** — same per-game activity inputs as the per-game stats above. |
| `form.last10.on_fire` / `ice_cold` | **Reduced.** Feasible if redefined around last-10 *raw per-game counts* (points/shots/hits/blocks), not per-60 rates — PWHL has no per-game TOI to normalize by. |
| `form.season.on_fire` / `ice_cold` | **Reduced, with a real caveat.** Conceptually portable (season rank vs. career baseline), but the PWHL only started play in 2023-24, so "career baseline" means at most ~3 prior seasons for anyone — far less history than an NHL veteran, so this comparison would be noisier and should say so plainly if ever built. |

**2.9.6 Code seams assuming NHL specifics (list only — not touched this probe):**

- `wingdex_pipeline/sources/nhl.py` — the entire module is NHL-endpoint-
  shaped (`api-web.nhle.com` / `api.nhle.com/stats/rest` URL builders,
  pagination at a 100-row cap, `cayenneExp` query building). A PWHL
  source would be a new, separate module, not an extension of this one
  (different base URL, different pagination model — PWHL's
  `limit=500` returns everything in one call, no cap to page around;
  different response envelope — JSONP-wrapped, needs unwrapping before
  any JSON parsing happens).
- `wingdex_pipeline/models.py` — the per-game skater row dataclass types
  `toi_seconds` as a non-nullable `int` (confirmed by reading the
  module this probe); `giveaways`/`takeaways` are already `int | None`
  so that half of the model already tolerates a league that doesn't
  have them, but TOI is not nullable yet. Admitting a PWHL skater row
  (no per-game TOI at all) would need `toi_seconds` to become
  `int | None` here, and then every downstream consumer of that field
  to handle `None` instead of assuming a real number.
- `wingdex_pipeline/metrics/rates.py` — `SKATER_RATE_SPECS` /
  `per_60()` assume a usable per-game or season TOI denominator is
  always there; per-game PWHL per-60 math would need to be disabled
  entirely (not just degraded) at the per-game level.
- `wingdex_pipeline/metrics/career.py` — built around one bulk
  "playerId-filtered, whole-career-in-one-call" endpoint that has no
  PWHL analog (2.8: no per-player game-log/career endpoint exists at
  all for PWHL). A PWHL career baseline would have to be built by
  summing per-game `gamesummary` pulls across every prior PWHL season,
  a fundamentally different (and far more expensive, call-count-wise)
  strategy than this module implements today.
- `wingdex_pipeline/completeness.py` (new this session) —
  `check_player_games_reconciliation`'s "did this player play" signal
  is `toi_seconds > 0` on our own per-game rows. That rule has no PWHL
  equivalent as written, since PWHL skater rows have no TOI field to
  test; a PWHL version would need to key off lineup-row presence (the
  player appears in `home_team_lineup.players[]` /
  `visiting_team_lineup.players[]`) instead.
- `config/leagues.json` itself is the one module/config already built
  league-agnostic on purpose (its own `$comment` says so, and the
  `pwhl` entry's `capabilities` map already matches everything this
  probe reconfirmed) — explicitly **not** a seam, called out here only
  so it isn't mistaken for one.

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
