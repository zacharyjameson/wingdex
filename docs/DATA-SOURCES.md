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

### 1.10 Phase D probe, 2026-12-22 — shift charts, shot-event detail, and net placement (shot location/deployment task)

**1.10.1 Shift chart endpoint: real, public, free, and accurate — but published on a lag.**
`GET https://api.nhle.com/stats/rest/en/shiftcharts?cayenneExp=gameId=<id>`
(no key/auth) returns one row per shift:

```json
{
  "id": 16919270, "gameId": 2026020367, "playerId": 8475151,
  "firstName": "Kyle", "lastName": "Palmieri", "teamAbbrev": "NYI",
  "teamId": 2, "period": 1, "shiftNumber": 1,
  "startTime": "00:43", "endTime": "01:34", "duration": "00:51",
  "typeCode": 517, "detailCode": 0,
  "eventDescription": null, "eventDetails": null
}
```

- **Goalies are included** (confirmed: a goalie's shifts are one row per
  period at the full period length, e.g. `"duration": "20:00"`, unless
  pulled).
- **`typeCode` is not exclusively "shift."** `517` is a real shift row.
  `505` rows are **goal markers interleaved into the same feed**
  (`duration: null`, `shiftNumber: 0`, `eventDescription`/`eventDetails`
  carrying the scorer/assists, matching play-by-play's own `505` =
  `goal` `typeCode`). **Any TOI/overlap computation must filter to
  `typeCode == 517`** — a `505` row has no duration so it's harmless to
  a naive sum, but it is not a shift and must not be treated as one
  (e.g. if ever counting shifts-per-game).
- **Reconciliation: exact, to the second.** Summed `517`-row durations
  for every Detroit skater **and the starting goalie** in game
  2026020367 (Nov 21 vs. NYI, chosen because it has shift data — see
  1.10.2) matched that game's already-ingested boxscore `toi_seconds`
  exactly (e.g. A. Copp 1211s/1211s, L. Raymond 1131s/1131s, J. Gibson
  [goalie] 3467s/3467s — 0 second diff on every player checked, skaters
  and goalie alike). High confidence in this endpoint's correctness.
- **Verified against real penalty events, not assumed:** `situationCode`
  on each play-by-play event (1.4) is a 4-digit string —
  `[awayGoalieInNet, awaySkaterCount, homeSkaterCount, homeGoalieInNet]`
  — confirmed by checking the code immediately after real penalty calls:
  a penalty on the away team (FLA) flips the next faceoff's code to
  `1451` (away 4 skaters, home 5 — home power play); a penalty on the
  home team (DET) flips it to `1541` (home 4, away 5). This is a
  simpler, authoritative alternative to deriving EV/PP/PK purely from
  shift-count overlap for Phase 3 — plan to use `situationCode` as the
  primary strength-state signal per shot/event and shift-derived
  skater-on-ice counts as the independent cross-check the task asked
  for, not the only source.

**1.10.2 The lag is the real finding: roughly 3-4+ weeks, not days.**
Checked across Detroit's 2026-27 season (all via the same endpoint,
`cayenneExp=gameId=<id>`, one call each):

| Game date | Game ID | Shift rows |
|---|---|---|
| 2026-10-02 | 2026020017 | 803 (present) |
| 2026-11-04 (SEA@CGY, non-DET sanity check) | 2026020250 | 764 (present) |
| 2026-11-21 | 2026020367 | 797 (present) |
| 2026-11-28 | 2026020417 | **0 (absent)** |
| 2026-12-03 | 2026020450 | **0 (absent)** |
| 2026-12-09 | 2026020496 | **0 (absent)** |
| 2026-12-11 | 2026020510 | **0 (absent)** |
| 2026-12-12 (the game play-by-play/boxscore were probed against in 1.2-1.4) | 2026020521 | **0 (absent)** |
| 2019-10-02 (historical sanity check) | 2019020001 | 837 (present) |

The cutover sits between Nov 21 and Nov 28 relative to "today" (2026-12-22)
— roughly a **3-4 week publication lag**, not a same-day or next-day
availability like boxscore/play-by-play. **This matters a lot for Phase
3:** a nightly pipeline can backfill shift/deployment data for games
from a month ago, but **cannot** compute "current lines" for last
night's game, or even last week's. Any deployment/lines feature for the
NHL side will always be showing a roughly-month-old picture for the most
recent stretch of the season — this needs to be stated plainly on the
site (see Phase 3 scoping decision), not presented as "tonight's lines."
Historical (6+ year old) and mid-season (this season, but more than
~4 weeks old) games are unaffected.

**1.10.3 Net placement (shot location *within the goal*, e.g.
glove/blocker/high/low): confirmed NOT available.** Every key observed
across every `shot-on-goal`/`goal`/`missed-shot`/`blocked-shot` event in
the probed game's play-by-play (1.4): `xCoord`, `yCoord`, `zoneCode`,
`shotType`, `shootingPlayerId`/`scoringPlayerId`, `goalieInNetId`,
`eventOwnerTeamId`, `assist1PlayerId`/`assist2PlayerId`, `awaySOG`/
`homeSOG`, `awayScore`/`homeScore`, `blockingPlayerId`, `reason` (for a
missed shot, e.g. "wide"), plus highlight-clip URLs. **No field anywhere
describes where in the net a shot was placed or where a goalie's
weakness lies** — `xCoord`/`yCoord` are ice-rink location (where the
shot was *taken from*), never net-relative. A glove-side/high-low
goalie weakness report is **not buildable from this feed** — see the
Phase 1 report for what this means for that specific owner goal.

**1.10.4 Coordinate normalization is straightforward for the NHL.**
Unlike PWHL (2.12), every play-by-play event carries an explicit
`homeTeamDefendingSide` field (`"left"`/`"right"`), confirmed to
alternate cleanly by period in the probed game (`right, left, right,
left, right` for periods 1-5, the 5th being the shootout). Normalizing a
shot to "every team attacks the same direction" is a direct lookup, no
inference needed: home's attacking side is the opposite of
`homeTeamDefendingSide`; away's is the same as it; flip `(x, y)` to
`(-x, -y)` (a 180° rotation, the standard convention — point-symmetric
about center ice, not a left/right mirror) for whichever team is
attacking the "left" end that period.

**1.10.5 The legacy HTML shift-report fallback is DEAD as of the Phase 3
live rollout, 2026-12-22.** The follow-up probe logged above (section
4's "Phase D follow-up probe" entry) confirmed `nhl.com/scores/
htmlreports/<season>/{TH,TV}<gameId>.HTM` working live for game
2026020417 (Nov 28): both TH and TV returned 200 OK and reconciled
exactly. During the Phase 3 live rollout, the SAME URL pattern, for the
SAME game id, now 404s — confirmed with a raw, unauthenticated GET
(same honest `USER_AGENT`, no browser headers): clean Apache-style
`404 Not Found` body (196 bytes, `Content-Type: text/html;
charset=iso-8859-1`), no redirect (`response.history` empty), not a
bot-detection/captcha page. Every one of 17 real games that needed the
fallback this rollout 404'd the same way — a total, not partial,
failure.

**Zero-call diagnosis performed before spending anything further**
(owner-directed): compared the exact URL string the pipeline builds now
against every independent record of what worked before --
`sources/nhl.py`'s `HTML_REPORTS_BASE` (`https://www.nhl.com/scores/
htmlreports`), this doc's own prose above, `tests/fixtures/nhl/
README.md`'s fixture-provenance note, and -- most tellingly -- the
cached real working response itself (`.cache/nhl-shiftreport-
TH-2026020417.html`), whose own embedded asset references
(`https://www.nhl.com/scores/htmlreports/scripts/toiTop.js`, `http://
www.nhl.com/scores/htmlreports/images/logocdet.gif`) confirm the
working page really was served from `www.nhl.com`, the same domain the
pipeline requests today. Season segment (`20262027`), `TH`/`TV` prefix,
and `.HTM` casing all match exactly what the doc above and the fixture
README describe, and match the literal attempted URL in the real 404
(`https://www.nhl.com/scores/htmlreports/20262027/TH2026020165.HTM`).
**No difference was found.** Per the owner's own decision rule for this
exact case ("if there is no difference ... STOP spending calls, treat
the fallback as dead"), no corrected-URL live test was run -- there was
no concrete correction to test.

**Conclusion: this fallback is dead, not salvageable without further
investigation this round.** Most likely explanation (unconfirmed): the
NHL retired or relocated this legacy reporting tool sometime between
the original probe and this rollout, both dated 2026-12-22 in this
doc's own log but separated by real wall-clock time across sessions.
The shift-chart API (1.10.1) remains the only working shift-data
source. Its own coverage has real, scattered gaps throughout the season
(confirmed live: 7 of Detroit's games from October-November, plus the
expected ~3-4 week trailing lag window, currently return zero rows) --
those games' shift/linemate data is simply unavailable for now, and the
site must say so plainly (count of games with shift data out of games
played, "through <date>"), never guess or silently drop them from a
denominator. Revisit the HTML-report path only if a future session has
a specific reason to -- e.g. trying the exact same URL again after
enough time has passed that a transient outage becomes less likely, or
discovering a replacement reporting tool at a different path.

**1.10.6 The fallback is now also REMOVED from the retry path itself
(NHL-shift-retry task, 2026-12-30), not just confirmed dead.** Zero
further live calls were needed to confirm this -- 1.10.5 above already
established, with zero ambiguity, that every attempt 404s. The reason
to actually remove the call (not just leave it dead-but-present) is the
bounded shift-data retry feature added the same day as 1.10.5
(`max_games_per_run`/`max_age_days`, see `docs/OPERATIONS.md`'s "Game-
gated refresh"): every retried "awaiting shift data" game was spending
**3 calls per attempt** (1 shift-chart + 2 HTML, home and visitor) to
learn, every single time, the same thing 1.10.5 already knew for
certain -- a guaranteed 404. `ingest_team_shifts` now marks a game
unavailable immediately once the shift-chart API itself returns zero
rows, so a retried game now costs **1 call per attempt**, not 3. The
HTML-parsing code itself (`sources/nhl.py`'s
`get_html_shift_report`/`parse_html_shift_report`/
`build_shift_intervals_from_html`/`HtmlShiftReportParseError`) is left
in place, unused -- a narrow "stop calling it" fix, not a broader
"delete the dead code" one; see CLAUDE.md's Open items for that as a
possible future cleanup.

**Calls used this probe: 12 of the 12 NHL budget** (6 to the shiftcharts
endpoint across different games to find the lag boundary, 1 historical
sanity check, 1 to re-derive game 2026020250's date, 1 to fetch+save the
full shift-chart payload used for the reconciliation above — the
`game-pbp.json`/`game-boxscore.json` reads for 1.10.1/1.10.3/1.10.4 were
served entirely from the Phase 0 probe's cached raw responses in
`.cache/`, zero additional calls).

---

### 1.11 Bio task, 2026-12-23 — height, weight, handedness (confirmed live)

**`GET https://api-web.nhle.com/v1/roster/{team}/current`** (no
key/auth; same endpoint already used elsewhere for roster-level work)
carries real bio fields directly on every roster entry, confirmed live
(DET roster, captured 2026-12-15, cached at `.cache/det-roster.json`
from an earlier, unrelated probe and reused here at zero additional
call cost):

```json
{
  "id": 8477429, "firstName": {"default": "Andrew"},
  "lastName": {"default": "Copp"}, "sweaterNumber": 18,
  "positionCode": "C", "shootsCatches": "L",
  "heightInInches": 73, "weightInPounds": 200,
  "heightInCentimeters": 185, "weightInKilograms": 91,
  "birthDate": "1994-07-08", "birthCity": {"default": "Ann Arbor"},
  "birthCountry": "USA", "birthStateProvince": {"default": "MI"}
}
```

under each of the `forwards`/`defensemen`/`goalies` top-level arrays.
One call resolves bio for every tracked player still on the team's
current roster -- the normal case.

**`GET https://api-web.nhle.com/v1/player/{id}/landing`** carries the
exact same three field names (`heightInInches`/`weightInPounds`/
`shootsCatches`) at the top level of its own, much larger response.
Confirmed live 2026-12-23 against all 6 tracked DET players who'd left
the current roster since being tracked (traded/waived) -- this is the
per-player fallback `metrics/bio.py`'s `ensure_nhl_bio` uses for anyone
the roster call didn't resolve, capped at a small number of calls per
run (see that module's docstring for why).

Both height/weight/handedness are treated as effectively permanent --
unlike a career baseline, a bio file is never re-fetched once written,
only re-derived if a future schema change requires rewriting its shape.

**Calls used this probe: 7 of the session's 8 NHL budget** (1 live
roster call, plus 6 live landing calls -- one per tracked player not
found on the current roster). All 30 tracked NHL players resolved to
real bio this round. (The test fixture `roster_det.json` was built
from a separate, already-cached `.cache/det-roster.json` -- from an
earlier, unrelated Dec 15 probe, not this one -- at zero additional
call cost; see `pipeline/tests/fixtures/nhl/README.md`.)

### 1.12 Team-data task, 2026-12-30 — league standings and team-level rate stats (confirmed live)

**`GET https://api-web.nhle.com/v1/standings/now`** (no key/auth, no
params) returns every team's current full standings row in one call --
confirmed live 2026-12-30:

```json
{
  "wildCardIndicator": true,
  "standingsDateTimeUtc": "2026-12-30T05:00:00Z",
  "standings": [
    {
      "teamAbbrev": {"default": "DET"}, "teamName": {"default": "Detroit Red Wings"},
      "conferenceName": "Eastern", "divisionName": "Atlantic",
      "gamesPlayed": 40, "wins": 15, "losses": 20, "otLosses": 5,
      "shootoutLosses": 3, "shootoutWins": 2, "points": 35, "pointPctg": 0.4375,
      "regulationWins": 13, "goalFor": 112, "goalAgainst": 125, "goalDifferential": -13,
      "l10Wins": 5, "l10Losses": 3, "l10OtLosses": 2,
      "streakCode": "L", "streakCount": 1,
      "homeWins": 8, "homeLosses": 10, "homeOtLosses": 3,
      "roadWins": 7, "roadLosses": 10, "roadOtLosses": 2,
      "leagueSequence": 28, "conferenceSequence": 14, "divisionSequence": 7,
      "wildcardSequence": 8
    }
  ]
}
```

32 rows, every field above present on every row. `shootoutLosses` is a
SUBSET of `otLosses` (an extra-time loss that specifically went to a
shootout), not additive -- `otLosses` alone is what adds into `points`
correctly. `wildcardSequence` is present even for a division's top 3
teams (who've already clinched a non-wildcard spot); this pipeline
only surfaces it on a team's own record when it's non-zero. Division
has 8 teams in the current (post-2021) alignment, conference 16; "of"
counts for division/conference/wildcard rank are computed from however
many rows share that `divisionName`/`conferenceName`/non-null
`wildcardSequence` in whatever standings payload is on hand, not
hardcoded -- see `sources/nhl.py`'s `parse_nhl_standings`.

**`GET https://api.nhle.com/stats/rest/en/team/summary`** (same
cayenneExp-query-builder shape already confirmed for skater/goalie
pulls -- hand-encoded, alphabetically-sorted clauses, a season-id
RANGE not an equality) returns one row per team:

```json
{
  "data": [
    {
      "teamFullName": "Detroit Red Wings", "gamesPlayed": 40,
      "goalsForPerGame": 2.75, "goalsAgainstPerGame": 3.05,
      "powerPlayPct": 0.21, "penaltyKillPct": 0.747664,
      "shotsForPerGame": 28.025, "shotsAgainstPerGame": 25.4,
      "faceoffWinPct": 0.492028, "goalsFor": 112, "goalsAgainst": 125
    }
  ],
  "total": 32
}
```

Identifies a team by `teamFullName`, not abbreviation (unlike every
other endpoint this pipeline reads) -- `sources/nhl.py` carries an
explicit, hand-reviewed `_TEAM_FULL_NAME_TO_ABBREV` table rather than
trying to derive one. No `shootingPct`/`savePct` field exists on this
report; both are computed (`goalsFor / (shotsForPerGame * gamesPlayed)`
and the save-percentage equivalent) from fields that ARE present.
Cross-reconciled against `standings/now`: DET's `goalFor`/`gamesPlayed`
matched exactly between the two endpoints (112/40 both ways).

**Recent results and upcoming schedule cost zero additional calls** --
the schedule response `ingest_team_games` already fetches every run
(`club-schedule-season/{team}/now`, section 1.1) already carries real
final scores on finished games (`homeTeam.score`/`awayTeam.score`) and
real future games (`gameState: "FUT"`), plus `gameOutcome.lastPeriodType`
(`"REG"`/`"OT"`/`"SO"`) to tell a regulation loss from an OT/SO loss
without guessing from the score alone. See `sources/nhl.py`'s
`build_recent_results`/`build_upcoming_games`.

**No per-game faceoff win/attempt COUNT field exists anywhere on the
boxscore** -- only `faceoffWinningPctg` (already ingested). Real counts
DO exist on play-by-play, already fetched once per game by
`ingest_team_shots` for shot events: every `typeDescKey: "faceoff"`
event carries `details.winningPlayerId`/`details.losingPlayerId`.
Confirmed live (`.cache/game-pbp.json`, 57 faceoff events in one real
game). Deriving faceoff counts from this would be free going forward
(same already-fetched response, no new call) but was NOT implemented
this round (see this session's handback) -- the ~36 already-ingested
real games would permanently lack it regardless, since a game file is
never rewritten once written.

**Calls used this task: 3 of 8 NHL budget** (`standings/now` x1,
`team/summary` x2 -- the first `team/summary` response wasn't saved to
disk before being needed for inspection, so a second, otherwise
identical call re-fetched and saved it). 5 of 8 left unspent.
`pipeline/tests/fixtures/nhl/standings_now.json`/`team_summary.json`
are real, trimmed 6-team subsets of these two live calls (CAR, FLA,
TBL, BOS, DET, TOR) -- see `pipeline/tests/fixtures/nhl/README.md`.

---

## 2. PWHL / HockeyTech (LeagueStat) feed

Base URL: `https://lscluster.hockeytech.com/feed/index.php`. Two
query parameters are required on every call: `key=446521baf8c38984` and
`client_code=pwhl` (both unofficial, publicly embedded in the PWHL's own
site — not a secret we're exposing).

**Quirk, corrected 2026-12-22 (Phase B `--source live` run):** responses
are **sometimes** JSONP-wrapped — the body is `(` + JSON + `)` — and
sometimes plain JSON, with no `callback=` param ever sent either way.
Confirmed live: `?feed=modulekit&view=seasons` (section 2.1) returns
plain JSON; `?feed=statviewfeed&view=schedule` (section 2.3) returns the
wrapped form. The original Phase 0 probe only ever checked a schedule-
shaped call and wrongly generalized "every endpoint" from that one data
point. `sources/pwhl.py`'s `strip_jsonp` now tries the wrapped form
first and falls back to parsing the text as plain JSON directly, rather
than assuming either shape.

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

Detroit Clutch = `team_id=10`, `code="DET"` this season. Team IDs appear
stable season-to-season (not reissued), but the pipeline still resolves
by `code` each run (`sources.pwhl.resolve_team_id`) rather than
hardcoding the id, since PWHL has added expansion teams before.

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

### 2.10 Phase B, 2026-12-22 — a real ingestion pipeline now exists

The seams listed in 2.9.6 are resolved: `sources/pwhl.py`,
`ingest.ingest_pwhl_team_games`, `peers.refresh_pwhl_league_peers`, and
`contract_canary.run_live_pwhl_canary` now exist, `--league pwhl` works
end to end against `--source live`, and `data/pwhl/` holds real Clutch
data (3 finished games as of this run: game_id 370 away @ Vegas,
373 home vs. NY, 386 home vs. Vancouver — the last of these had been
scheduled-but-unplayed as of the 2026-12-17 probe and has since been
played for real). Two new, real findings from this run, beyond the
JSONP-wrapping correction already folded into the top of section 2:

- **The one ambiguous bare `"F"` skater position code (predicted in
  2.9.3 from a single sighting) occurred again for real**, live, in
  this run's league-wide skater pull: player_id 213, Anneke Rankila.
  `peers.merge_pwhl_skater_peers` skips a row whose position code isn't
  one of config/leagues.json's pwhl `position_groups` entries, with a
  printed warning, rather than crashing the entire league-wide peer
  refresh over one player elsewhere in the league this pipeline isn't
  even ingesting games for.
- **PWHL goalie per-game rows have no `decision` (W/L) field at all**
  in the observed `gamesummary` shape — confirmed again on all 3 games
  this run. `GoalieGameStat.decision` is written as `null` for every
  PWHL goalie row rather than guessed from the final score (see
  `sources/pwhl.py`'s `_parse_pwhl_goalie_row`).

Live call budget used this session: 1 (an initial `seasons` call that
hit the JSONP-wrapping bug above before the fix) + 8 (`seasons`,
`teamsbyseason`, `schedule`, 3× `gamesummary`, league skaters, league
goalies — the first real `run --league pwhl --source live`) + 6 (a
follow-up `canary --league pwhl --source live`) = 15 calls total, well
inside the 40-call Phase B budget. 1 req/sec, honest User-Agent
throughout (`http.py`'s `RateLimitedSession`, shared with the NHL
side) — no retries or backoff triggered.

As of this probe (2.11 below superseded this): not carried over from NHL
for PWHL, all gated by one `config/leagues.json` flag
(`capabilities.advanced_metrics`): career baseline comparison, style
archetypes, and the rate-based (percentile + trend) path to a form tag.
The streak-based path to a last10 "on fire" tag was the one exception
(`metrics/streaks.py` is purely count-based, no TOI/per-60 math
involved). **Superseded 2026-12-22 (Phase C, see 2.11.5 below):**
`capabilities.advanced_metrics` was split into `rate_form`/`style`/
`career`; PWHL now has `rate_form: true, style: true` (real per-game
skater TOI via `gameshifts`) but still `career: false`.

### 2.11 Phase C probe, 2026-12-22 — per-game skater TOI exists after all (via `gameshifts`), plus a usable career endpoint and a free, current, CC-BY mirror of it all

This probe's question: does richer free PWHL data exist beyond what 2.1–2.10
found — specifically per-game skater TOI, shot/strength-state detail, and
multi-season history for Clutch players. Method: read the open-source
`fastRhockey` R package (`sportsdataverse/fastRhockey` on GitHub —
`pwhl_game_shifts.R`, `pwhl_player_toi.R`, `pwhl_game_corsi.R`, `pwhl_pbp.R`,
`pwhl_player_game_log.R`, `pwhl_player_stats.R`, `pwhl_season_id.R`,
`hockeytech_helpers.R`) and the Python `pwhl-scraper`
(`IsabelleLefebvre97/pwhl-scraper` — `api/endpoints.py`,
`scrapers/play_by_play.py`) — zero live calls spent on this step, GitHub
source reading only. Then 11 live calls against the same feed/key/base URL
as the rest of this section (1 req/sec, this project's real `USER_AGENT`),
well inside a 25-call budget (shifts/TOI 6/12, play-by-play 2/5, history
3/8), plus 1 small CSV download from a public GitHub Releases asset.

**2.11.1 Per-game skater TOI exists:
`?feed=modulekit&view=gameshifts&game_id=<id>`.**

Missed by every earlier probe in this doc because 2.4/2.6/2.9 only ever
looked at the box-score and league-stats *views*, never `gameshifts`.
Confirmed live for all 3 of Detroit's finished games this season (370, 373,
386) and one non-Detroit game (544, TOR @ SJ) found via a league-wide
schedule pull (`?feed=modulekit&view=scorebar&numberofdaysahead=10000&
numberofdaysback=10000` — useful on its own, see 2.11.3) — a league-wide
capability, not something special about Detroit. Shape:
`payload.SiteKit.Gameshifts.{home,visitor}[]`, one entry per player
(`player_id`, `first_name`, `last_name`, `jersey_number`), each with a
`shifts[]` array of `{period, start_time, end_time, length, goal_on_shift,
penalty_on_shift}` — all `MM:SS` countdown-clock strings. Confirmed present
for skaters, not just goalies (e.g. Shiann Darkangelo, a Detroit forward,
had 29 shifts in game 373).

**Exact reconciliation, not approximate:** summing `length` across a
player's shifts in Detroit's 3 finished games and comparing to that
player's season-aggregate `ice_time_minutes_seconds` from the league
skater-stats view (2.6/2.9) matched to the second for all 3 players
checked:

| Player | Sum of 3 games' shifts | League-wide season aggregate |
|---|---|---|
| Hilary Knight | 4351s = 72:31 | 72:31 |
| Cayla Barnes | 3928s = 65:28 | 65:28 |
| Shiann Darkangelo | 3152s = 52:32 | 52:32 |

This resolves the single biggest gap 2.4–2.9 identified: **per-game skater
TOI is available, it's just on a different view than the box score.**
Per-60 rate stats, rate-based form tags, and style archetypes were
unlocked by adding one more fetch per game, not by waiting on a richer
feed that doesn't exist — see 2.11.5 for the implementation.

**Goalies appear in `Gameshifts` too** (confirmed: Nicole Hensley,
game 370, 4 shifts of ~20:00 each = one per period/OT). Harmless for
the skater-TOI merge (`sources/pwhl.py`'s `merge_shifts_into_game_document`
only looks up ids present in the game document's own `skaters` list,
never `goalies`), but worth knowing if this view is ever used for
anything else: it is not skaters-only.

**Timing:** game 544 (TOR @ SJ) was played 2026-12-20, two days before this
probe (2026-12-22), and its shifts were already fully populated —
consistent with 2.10's note that `gamesummary` is available same-day/
next-day; `gameshifts` appears to follow the same timeline. Not tested
closer to game-day than "2 days later" — don't read this as a same-night
guarantee.

**2.11.2 Play-by-play: a second, richer endpoint exists
(`statviewfeed&view=gameCenterPlayByPlay`), but neither PBP endpoint
carries raw on-ice/strength state — that's still a derived computation.**

Two distinct PBP endpoints share the same `game_id`:

- `?feed=gc&tab=pxpverbose&game_id=<id>` — the one 2.5/2.9 already
  documented. Event vocabulary reconfirmed on a 4th game (370):
  `goalie_change`, `faceoff`, `shot`, `hit`, `blocked_shot`, `goal`,
  `penalty` — **still no `missed_shot`**, confirming Corsi/Fenwick are
  proxies here too, not a probe artifact. Penalty events carry `minutes`,
  `minutes_formatted`, `penalty_class` (`"Minor"` in every one of the 4
  penalties checked this round — **no fighting major observed in any
  probed game**, so that case remains unconfirmed either way),
  `lang_penalty_description` (free text, e.g. `"Tripping"`, `"Boarding"`),
  `pp` (whether it produced a power play), `bench`, `penalty_shot`.
- `?feed=statviewfeed&view=gameCenterPlayByPlay&game_id=<id>&league_id=` —
  used by `fastRhockey`'s `pwhl_pbp()`, not previously documented here.
  Richer **goal** events only: nested `scoredBy`/`assists`/`goalie` objects
  plus a `properties` block with real booleans — `isPowerPlay`,
  `isShortHanded`, `isEmptyNet`, `isPenaltyShot`, `isInsuranceGoal`,
  `isGameWinningGoal` — and `plus_players`/`minus_players` arrays (the
  players actually on ice for that goal). **Confirmed NOT present on
  `shot`/`blocked_shot` events in this same response** — only goals carry
  on-ice context. `fastRhockey`'s own `pwhl_game_corsi.R` confirms this
  isn't a raw-feed gap we missed: it builds on-ice Corsi/Fenwick by
  cross-referencing `pwhl_pbp()` against `pwhl_game_shifts()`'s start/end
  timestamps itself (`hockeytech_enrich_pbp()`), the same join we'd have to
  write ourselves. `corsi_includes_missed = FALSE` is hardcoded in that
  package too, matching our own finding.
- Shot/blocked_shot location and quality fields reconfirmed on both
  endpoints: `x_location`/`y_location` (or `xLocation`/`yLocation`),
  `shot_type_description`, `shot_quality_description`/`shotQuality` (e.g.
  `"Non quality on net"`, `"Non quality blocked"`).

**2.11.3 History: a real per-player career endpoint exists, and a free
pre-aggregated mirror of the whole feed exists too.**

- **`?feed=modulekit&view=player&category=seasonstats&player_id=<id>`**
  (found in `fastRhockey`'s `pwhl_player_stats.R`, corrects 2.8's "no
  per-player endpoint found" — that was true only for *game-by-game* logs,
  not season-by-season career stats). One call returns every PWHL season
  the player has played, **across every team**, plus a `Total` row —
  confirmed live for Hilary Knight (player_id 13): 4 rows, PWHL Boston
  (2024) → Boston Fleet (2024-25) → Seattle Torrent (2025-26) → Detroit
  Clutch (2026-27 so far), `Total` GP 79 matching the sum of the 4 rows
  exactly. Also confirmed the clean "true rookie" case for a Detroit player
  with no PWHL history before this season (player_id 347, Casey Borgiel):
  exactly 1 `regular` row (this season) + `Total`, no error, no
  empty-but-ambiguous response. **This is a better shape than the NHL
  career workaround** (1.9.3) — keyed directly by `player_id`, no
  name-substring-match risk at all.
- Season-aggregate TOI is **not** in this `seasonstats` payload
  (`minutes_played`/`seconds_played` came back `None` for every skater row
  checked) — consistent with 2.6's finding that TOI lives on the
  league-wide stats view, not the player-career view. A PWHL career-TOI
  baseline would need one extra per-season league-stats pull per prior
  season, not a single call.
- **The league-wide schedule/`scorebar` view, pulled with a large
  `numberofdaysback`/`numberofdaysahead` window, returns the entire
  league's game history back to the 2023-24 inaugural season in one call**
  (535 games, confirmed) — confirms Detroit Clutch has **zero games before
  `season_id=10`** (this season's preseason) — a true expansion team, no
  team-level history to carry over, only individual players' histories via
  the endpoint above.
- A prior season's league-wide skater stats (`season=8`, 2025-26,
  pre-expansion 8-team league) pulled cleanly and cross-validated exactly
  against Hilary Knight's career row (GP 22, PTS 14, both sources agree) —
  confirms historical seasons are readable the same way as the current one,
  just by changing `season`/`season_id`.
- **Free, CC-BY-4.0-licensed, daily-updated mirror of essentially this
  entire feed already exists and is far enough along to use directly:**
  `sportsdataverse/fastRhockey-pwhl-data` (built from
  `fastRhockey-pwhl-raw`'s daily scraper) publishes to GitHub Releases on
  `sportsdataverse/sportsdataverse-data` under tags `pwhl_pbp`,
  `pwhl_player_boxscores`, `pwhl_rosters`, `pwhl_schedules` — Parquet/CSV/
  RDS, one file per season 2024–2027, `timestamp.json`/`.txt` showing a
  same-day refresh (checked 2026-12-22: `.rds`/`timestamp.txt` assets dated
  hours earlier the same day). Downloaded `player_box_2027.csv` (one small
  file, 83KB) and confirmed it **already contains per-game skater TOI**
  (`toi` as `MM:SS`, `time_on_ice` as decimal minutes) — summed from the
  same `gameshifts` view — and the 3 Detroit rows match our own
  `gameshifts`-derived totals for Hilary Knight to the second (24:44 /
  25:37 / 22:10 across games 373/370/386). The repo's `LICENSE` file is
  CC BY 4.0 (attribution required, no other restriction).

**2.11.4 Recommendation.**

1. ~~Highest-value, lowest-risk next step: add `gameshifts` to the PWHL
   ingestion pipeline~~ **Done 2026-12-22, see 2.11.5.**
2. **Add the `seasonstats` career endpoint as PWHL's career-baseline
   fetch**, mirroring `metrics/career.py`'s NHL path — simpler than the
   NHL one (direct `player_id` key, no name-substring risk), but note it
   has no TOI, so a career per-60 baseline would need per-season
   league-stats pulls layered on top, not this one endpoint alone. Also
   note: most current Clutch roster players will have 1-3 prior PWHL
   seasons on *other* teams (this is an expansion-draft roster), so a
   "career baseline" for Clutch is really "this player's whole-league
   history," same framing as the NHL traded-player case.
3. **Treat `fastRhockey-pwhl-data`/`sportsdataverse-data` as a good
   one-time historical-backfill source, not a nightly dependency.** Free,
   clearly licensed (CC BY 4.0 — needs an attribution line if used), and
   verified accurate, but it's a third party's pipeline with its own
   uptime/schedule risk; relying on it nightly would trade one unofficial
   dependency (HockeyTech direct) for two (HockeyTech + this mirror's own
   daily job). Good for seeding 2024-2026 history fast without hundreds of
   our own `gameshifts`/`gamesummary` calls against the live feed; not a
   replacement for calling the live feed for the current season's nightly
   runs.
4. **Do not build the on-ice Corsi/Fenwick-by-shift join (`fastRhockey`'s
   `pwhl_game_corsi` approach) for v1.** Real and buildable (we now have
   both ingredients — PBP events and shifts — confirmed), but out of scope
   per this project's "no deployment analysis" / "don't gold-plate" rules,
   and the missing-shot-events gap means it's a proxy Corsi even once
   built. Feasible-later, not a v1 recommendation.
5. **Fighting-major detection remains unconfirmed either way** — all 7
   penalty events seen across 2 probed games this round were 2-minute
   minors. Not worth a dedicated live search given this probe's budget; if
   a style label ever needs this, it's one more field
   (`penalty_class`/`minutes`) already present on every penalty event, just
   never observed at a 5-minute value yet.

**2.11.5 Implemented, 2026-12-22.** `gameshifts` is now a second,
separate fetch per finished PWHL game (`sources/pwhl.py`'s
`parse_game_shifts`/`merge_shifts_into_game_document`,
`ingest.py`'s `enrich_pwhl_games_with_shifts`), same one-fetch-per-
finished-game idempotency contract as `gamesummary`, mark-unavailable-
not-guess on failure. `config/leagues.json`'s `advanced_metrics` flag
split into `rate_form`/`style`/`career`; PWHL now has the first two
true, `career` still false (item 2 above not built this round). Real
run against Detroit's 3 finished games (370, 373, 386) reconfirmed
2.11.1's table exactly (same 3 players, same per-second totals) and
found no new discrepancies:

- Team-level skater-TOI-vs-goalie-TOI-proxy ratio across the 3 games:
  4.57x–4.83x (goalie TOI as a per-game "game length" proxy, since no
  independent period/OT length is parsed) — informed this
  implementation's plausibility-check bands in `completeness.py`
  (warn outside 3.5x–6.5x, hard-fail outside 2.0x–9.0x; real data sits
  comfortably mid-band).
  - Every DET skater who appeared in `gamesummary` for a game also had
    a matching `gameshifts` row in all 3 games (zero missing entries).
  - Per-player reconciliation (own 3-game TOI sum vs. league-wide
    season-aggregate TOI) matched exactly (0s diff) for every one of
    the 20 Detroit skaters checked in the real `--source live` run —
    no soft warnings, let alone a hard failure.
- A real near-zero-TOI case: Jessica Adolfsson (player_id 215) dressed
  for game 386 and logged exactly 2 shifts totaling 3 seconds of ice
  time for the whole game — confirms the pipeline's "mark it and
  report the real tiny number, don't guess or round up" approach
  handles a genuine edge case, not just a hypothetical one.

### 2.12 Phase D probe, 2026-12-22 — shot-event detail, net placement, and coordinate orientation (shot location/deployment task)

Re-read the already-cached `pxpverbose` response for game 373 (2.5, zero
new calls) plus two newly-fetched games — 370, 386, both real Detroit
Clutch games already in local history — for shot x/y, net placement,
and whether `x_location` is normalized across periods/teams. 2 of the
6-call PWHL budget used; 4 unused.

**2.12.1 Shot/goal/block event shape, fully observed.** Every
`shot`/`goal`/`blocked_shot` event carries: `x_location`, `y_location`
(ice coordinates — larger integer scale than NHL's, this feed's rink
spans roughly 0-570 on x and 0-290 on y, not ±100/±42), `shot_type` +
`shot_type_description`, `quality` + `shot_quality_description` (e.g.
"Quality on net" / "Non quality blocked" / "Quality goal" — a
shot-quality label PWHL's feed has that NHL's doesn't, not shot
*location in the net*, see 2.12.2), `player_id`/`player` (shooter,
full name+team), `goalie_id`/`goalie` (full name+team), and for a
`blocked_shot`, `blocker_player_id`/`blocker`. Clean, well-identified,
no gaps.

**2.12.2 Net placement: confirmed NOT available, same conclusion as
NHL (1.10.3).** No field in any observed shot/goal/block event
describes *where in the net* a shot was placed — `x_location`/
`y_location` are ice-rink position (where the shot was taken from),
`quality`/`shot_quality_description` is a shot-danger label, not a net
coordinate. A glove-side/high-low goalie weakness report is not
buildable from this feed either.

**2.12.3 Coordinate orientation: solid for periods 1-2, genuinely
unreliable for period 3+ in some games — this is the headline finding
of this probe.** Unlike NHL, this feed has **no field stating which
end either team defends** — orientation has to be inferred from the
data itself. Checked three real games (373, 370, 386) by period and
home/away:

| Game | Per 1 home avg x | Per 2 home avg x | Per 3 home avg x | Per 4/OT home avg x | Away avg x (same periods) |
|---|---|---|---|---|---|
| 373 | 110.6 | 114.1 | **478.1** | — | ~455-490 throughout |
| 370 | 136.5 | 177.9 | 152.5 | 72.7 | ~478-524 throughout |
| 386 | 104.6 | 96.6 | **372.5** | — | ~448-503 throughout |

In periods 1-2, home and away cluster on clearly opposite sides of the
rink in all three games (home low-x, away high-x) — a reliable split.
**In period 3, two of the three games (373, 386) show home's shots
shifting sharply toward away's side** (373 nearly converges completely;
386 partially), while **game 370 shows no shift at all**, even into a
4th (OT) period. Cross-checked against **goal locations specifically**
(sparser but unambiguous — a goal is, almost definitionally, right at
the net it was scored in): in game 373, the home team's two period-3
goals are at x≈511-518, a real jump from its period-1 goal at x=45 —
**this is a genuine end switch, not sampling noise**. In game 386 the
single period-3 home goal (x=39) stayed on the *low* side, contradicting
that game's period-3 shot-average shift — meaning the average was
likely skewed by a handful of long defensive-zone shots/blocks, not a
real end switch for that game. Game 370's goals confirm no switch at
all in that game, consistent with its shot averages.

**Conclusion: there's no fixed alternating-period rule here (unlike
NHL's explicit field) — some games switch ends partway through, some
don't, and it isn't reliably detectable from period number alone.**
Treat PWHL coordinate normalization as **lower-confidence than NHL's**.
The honest approach for Phase 2 (if shot charts are built for PWHL) is
a **per-game, per-period empirical derivation** — primarily from that
period's goal locations when any exist (unambiguous), falling back to
each team's own median shot x for periods with no goal, and explicitly
flagging (not silently guessing) any period where the two teams'
distributions don't clearly separate. This is more engineering effort
than a hardcoded flip rule and will still carry real uncertainty for
some games/periods — see the Phase 1 report for the scoping
implication.

### 2.13 Phase 1+2, 2026-12-23 — real shot-event ingestion, clock convention, and the goal/shot-duplication finding

Built real `data/pwhl/det/shots/<gameId>.json` ingestion against
`?feed=gc&tab=pxpverbose&game_id=<id>` (2.5 above) for all 3 real
finished Detroit Clutch games on file this season (370, 373, 386,
confirmed still current via a live schedule re-check before ingesting
— no 4th game had been played). **Zero live calls spent on this
section's own research/validation** (reused `.cache/pwhl-game{370,373,
386}-pxp.json`, raw bytes already cached from the 2026-12-22 probe);
**1 live call total** for the whole task (a schedule re-check,
confirming the cache was still current) — the actual production
ingestion ran against that same cached data via a one-off replay
script, spending nothing further.

**2.13.1 Clock convention: `pxpverbose`'s `s` field is ELAPSED seconds
in the period, NOT countdown — a different convention than
`gameshifts` (2.11.1, which is countdown).** Confirmed by cross-
checking `time_formatted`/`time` (MM:SS) against `s` across many real
events, e.g. `s: 390` for `time_formatted: "6:30"` = 6×60+30 = 390.
`period_id` (a numeric string, e.g. `"1"`) is the reliable period field
on every shot/blocked_shot/goal event — the plain `period` field's
format varies ("1" on shot/blocked_shot events, "1st"/"3rd" on goal
events) and should never be parsed as a number.

**2.13.2 Every real goal appears TWICE — a `shot` event (the real
attempt) and a separate, informational `goal` event (scorer/assists/
plus-minus detail) — turning the `goal` event into a second shot would
double-count.** A `shot` event's `quality` field is always one of "1"
(Quality on net), "2" (Non quality on net), "5" (Quality goal), or "6"
(Non quality goal) — confirmed **no quality code ever means "missed the
net"**: the feed has no missed-shot event type at all (corroborates
2.9.1/2.11.2), so every "attempt" count built from this feed (here and
in `metrics/line_effectiveness.py`) is a Corsi-style proxy (on-net +
blocked, never + missed) — labelled as such everywhere it's shown, same
caveat NHL's own play-by-play already carries for this feed generally.
A `blocked_shot` event's `quality` is "7" (Non quality blocked) or "8"
(Quality blocked) and carries `blocker_player_id` separately.

**2.13.3 Box score's `shots` field (not `shots_on`) is the correct
cross-check for total shot attempts — a real, surprising quirk.**
`shots_on` is gated to quality ∈ {"1", "5"} ("Quality" tier only) and
systematically UNDERCOUNTS real attempts — confirmed by comparing
per-player `shot` event counts from pxpverbose against both box-score
fields across all 3 real games: `shots` matched exactly (e.g. 24 for
one team, 19 for the other, zero discrepancy); `shots_on` did not. The
opponent-side equivalent check is symmetric and equally exact: a
team's own `shots` total matches the OPPONENT GOALIE's `shots_against`
field exactly (33/19/29 vs. 33/19/29 across the 3 games), and goals
similarly match `goals_against` exactly. **This is a pre-existing
quirk of the feed, not something fixed in the already-shipped
`SkaterGameStat.shots_on_goal` field** (out of scope to touch this
round — that field's existing behavior is unchanged; this finding only
affects the NEW shot-event validation in `ingest.py`, which checks
against `shots`/`shots_against`/`goals_against`, never `shots_on`).
Per-player blocked-shot reconciliation (pxpverbose `blocker_player_id`
vs. box score `shots_blocked_by_player`) is exact: 0 mismatches across
all 3 games (57 player-checks total).

**2.13.4 Scorer-on-ice alignment: needs an INCLUSIVE shift-end bound.**
Checking whether a goal's scorer was on ice (per already-ingested
`gameshifts` intervals) at that goal's own elapsed second, using an
exclusive end bound (`start <= s < end`) gave poor hit rates (2/9,
3/5) — two real goals in game 373 were scored at the EXACT second a
shift was recorded as ending, an independent-clock-rounding artifact
between the pxp and gameshifts feeds, not a real "already on the
bench" case. Switching to an inclusive bound (`start <= s <= end`)
fixed both, raising hit rates to 9/9 (game 370) and 5/5 (game 373).
Game 386 still shows 2/3 (67%) even with the fix — confirmed (by
inspecting the raw cached `gameshifts` JSON directly, not a parsing
bug) to be a genuine gap in the shift feed for one player (Casey
Borgiel, player_id 347) around the moment of her goal: her real
shift list has entries at `[332, 358]` and `[879, 909]` in that
period, nothing near her goal's `s=495`. Root cause not pursued
further (isolated to one player, one moment, one game).
`ingest.py`'s `SCORER_ON_ICE_RELIABILITY_THRESHOLD = 0.5` was chosen
specifically so this one diagnosed anomaly doesn't exclude an entire
game's forward-trio attribution, while still catching a genuinely
misaligned game — see that constant's own comment for the full
reasoning; revisit once more real PWHL games exist to check it
against.

**2.13.5 Strength state is derived, not read from the feed** (PWHL's
play-by-play carries no strength-state field at all, unlike NHL's
`situationCode`) — reuses the same shift-overlap strength-state sweep
already built for deployment/lines (`metrics/deployment.py`'s
`all_strength_segments`/`smooth_strength_segments`/`state_at`, same
smoothing, same `min_strength_segment_seconds` threshold), applied to
each game's own already-ingested shift intervals. A game with no shift
data on disk gets `strength_state="other"` for every shot — never a
guess.

**2.13.6 Orientation still not derived (Phase 3, this task, explicitly
skipped) — x_norm/y_norm/zone are null for every PWHL shot.** 2.12.3's
finding stands (no reliable per-period attacking-direction rule); this
round's shots are stored with real, unnormalized `x`/`y` only. The
stretch-goal orientation derivation described in 2.12.3's own
conclusion was not attempted this round — Phases 1+2 (real shot
ingestion + line effectiveness) were already full-sized on their own,
and the task's own instructions were to attempt Phase 3 only if 1+2
came in "clean and small," which they didn't (confirmed real,
substantial findings/fixes above, not a trivial port).

### 2.14 Orientation-derivation task, 2026-12-23 — a conservative, per-period derivation, built and shipped (zero live calls)

Picked up 2.12.3/2.13.6's stretch goal: derive attacking direction
per (game, period, team) from the already-cached raw `pxpverbose`
responses for all 3 real finished Clutch games (370, 373, 386) —
**zero live calls** (`.cache/pwhl-game{370,373,386}-pxp.json`, same
files 2.13 already validated against). `sources/pwhl.py`'s
`derive_period_orientations` implements the algorithm, signals
strongest-first, exactly as 2.12.3 recommended but made explicit and
conservative rather than best-effort:

1. **Goal anchor.** A team's own goal(s) that period must agree on one
   side of rink center (285 on this feed's x scale, see 2.12.1) to be
   usable as that team's anchor at all — if a team's own goals that
   period land on different sides, that evidence is unusable
   (`conflicting_goal_evidence_same_team`), never picked arbitrarily.
2. **Mutual constraint.** The two teams always attack opposite ends. If
   BOTH have an independent goal anchor, they must disagree, or the
   period is UNORIENTED — this is the PHYSICAL-IMPOSSIBILITY case
   2.12.3 flagged in game 373's period 3 (home's two goals at x≈511/518
   and away's two goals at x≈456/557 are the SAME side, which can't
   both be a genuine anchor at once). If only one team scored, the
   other's side is inferred as its negation.
3. **No goal either team that period → UNORIENTED**, explicitly never
   falling back to shot medians as the PRIMARY signal (2.12.3's own
   finding: medians alone can be misleading).
4. **Median cross-check.** For a team with ≥3 shots that period whose
   median x sits outside a 20-unit margin of rink center, its sign must
   agree with its (own-or-inferred) side, or the period is UNORIENTED
   (`shot_median_contradicts_orientation`) — this is 2.12.3's game 386
   period 3 case (home's own goal at x=39 is low, but home's own
   period median is 467, high — the two pieces of evidence from the
   SAME team disagree with each other, so the period is never resolved
   by trusting one over the other).
5. Otherwise ORIENTED: shots are mirrored about rink center
   (`rink_center_x`/`rink_center_y`, 285/145 — see 2.12.1's coordinate
   range) so every shooter's team attacks the HIGH-x side, matching the
   existing zone map's own assumption (`config/leagues.json`'s pwhl
   `shot_zones.zones`, whose bounded zones sit near x's high end); zone
   is then looked up the same way NHL's shots already are.

**Real result across all 3 games** (re-derived this way, matching this
session's hand-validation exactly before the code was trusted):

| Game | Periods | Oriented | Unoriented (reason) |
|---|---|---|---|
| 370 | 1, 2, 3, 4 (OT) | all 4 | — |
| 373 | 1, 2, 3 | 1 only | P2: no goal either team; P3: both teams' own goals land on the same side (physical-impossibility case above) |
| 386 | 1, 2, 3 | 1 only | P2: no goal either team; P3: home's own goal contradicts home's own shot median (same-team-disagreement case above) |

Shots placed (oriented): 89/89 (370, 100%), 17/65 (373, 26.2%), 27/76
(386, 35.5%) — **133/230 ≈ 58% overall** across the 3 real games this
season. Every oriented real goal lands in an attacking-half zone except
one (game 370 period 1, a home-team goal at raw (104, 217) normalizes
to (466, 73), which falls into `neutral_other` — a real, pre-existing
gap in the hand-drawn zone boundaries between `high_slot`'s y-range and
`right_circle`'s x-range, not an orientation bug; the zone map was
already marked PROPOSED/first-cut before this task and stays that way).
11 of 12 real oriented goals (91.7%) land in a genuinely-named
attacking zone.

Re-derivation runs every pipeline run (not a one-time fix), so coverage
can only grow as a period later acquires a goal it didn't have before —
never shrinks, never silently reinterprets an already-oriented period.
`config/leagues.json`'s `pwhl.capabilities.shot_location` flips to
`true`; `player_metrics.schema.json`'s `shot_zones` gains
`shots_placed`/`shots_unoriented` so the site can show real coverage
("placed N of M shots") rather than imply full coverage. PWHL's line-
effectiveness trios (`metrics/line_effectiveness.py`) now get real,
non-null `slot_for`/`slot_against` too, computed only from the subset
of their shared ice time that falls in an oriented period.

**2.14.1 Jersey numbers: already on file for both leagues, zero new
calls needed.** Checked first, per this task's own instructions, before
spending any of its live-call budget: PWHL's `gameshifts` rows (2.11.1)
already carry a `jersey_number` field per skater, already parsed into
`sources/pwhl.py`'s `SkaterGameStat.sweater_number`/
`GoalieGameStat.sweater_number` (same field NHL's boxscore
`sweaterNumber` already populates, `sources/nhl.py`) and already
confirmed non-null in real on-disk game data for both leagues. The
jersey-number task (2026-12-23) only needed to read the already-parsed
value off a player's most recent game row — 0 of the task's 4-call
budget was spent.

### 2.15 Real-rink-graphic task, 2026-12-23 — PWHL's raw coordinate grid is not in feet, and not on one uniform scale per axis (zero live calls — analysis of already-cached data)

The real-rink-graphic brief asked for a true rink diagram drawn in real
feet. NHL's `x_norm`/`y_norm` are already real feet (confirmed earlier,
1.10.4/2.12 — `config/leagues.json`'s own NHL `shot_zones` block
already uses feet: blue line 25, goal line 89, boards 100, half-width
42.5). **PWHL's are not** — after the existing attacking-side mirror
(2.12.3/2.14), PWHL's post-mirror coordinates stay in the feed's own
raw unit grid, with `rink_center_x=285`/`rink_center_y=145` (already
known) and an observed real range across every event (not just shots)
in the 3 cached games on file (`.cache/pwhl-game{370,373,386}-pxp.json`)
of roughly x∈[3,595], y∈[1,299].

**x-axis: a strong, goal-anchored fit.** Four known anchor pairs
(raw unit → real feet): center ice (285→0), the blue line (356→25,
from `pwhl.shot_zones`'s own already-known value), the goal line
(539→89, from where real goals cluster in the raw data — the same
basis the pre-existing config already used), and the boards (570→100).
A least-squares line through these four points fits with residuals
under 0.1ft at every single anchor — about as strong a fit as this
kind of empirical calibration gets. Slope: `units_per_foot_x ≈ 2.854`
(i.e. 1 raw x-unit ≈ 0.350ft).

**y-axis: a real but weaker estimate — no equivalent anchor exists.**
Nothing in this feed carries a net-width, crease-width, or similar
cross-axis signal to anchor the y-scale the way goals anchor x. The
only available evidence is the empirical half-width of the real
observed y-range across every event in the 3 games on file (roughly
149-154 raw units from center to the widest observed points), checked
against the rink's known true half-width (42.5ft) — giving
`units_per_foot_y ≈ 3.5`. **This is explicitly weaker evidence than
the x-axis fit** (a handful of extreme observed points standing in for
a real physical anchor, not a direct measurement) and is recorded as
PROPOSED, not owner-locked, in `config/leagues.json`'s own
`coordinate_system_note` for `pwhl.shot_zones` — worth revisiting once
more PWHL games are on file.

Both constants live in `config/leagues.json`'s `pwhl.shot_zones` block
(`units_per_foot_x`/`units_per_foot_y`, alongside the already-existing
`rink_center_x`/`rink_center_y`) and are applied in `sources/pwhl.py`'s
new `_units_to_feet`, called immediately after the existing attacking-
side mirror and before the zone lookup. This is a real, intentional
change to every already-stored PWHL shot document's `x_norm`/`y_norm`
values (feet now, not raw units) — the 3 real shots files were deleted
and regenerated from already-cached raw play-by-play (zero live calls)
to pick up the new scale. A direct real-data consequence, also fixed
in the same task: the shot-zone map itself was separately retiled to
close a real gap (see `docs/METRICS.md`'s "Shot-location zones"
section) — together, the unit-to-feet conversion and the retiling mean
the one real PWHL goal that used to land in `neutral_other` (game 370,
period 1) now lands in a proper named zone, and all 9 real PWHL goals
across the 3 games on file land in named zones, none in a catch-all.

---

### 2.16 Bio task, 2026-12-23 — height, weight, handedness (confirmed live)

Same `?feed=modulekit&view=player&player_id=<id>` base shape already
confirmed live for career stats (2.11.3/2.11.4), with a different
`category`. Two guesses at the category name failed before the real
one was found, all three confirmed live 2026-12-23 against player_id
196 (Cayla Barnes):

- `category=bio` and `category=playercard` **both fail** -- the
  response body is `"737: Statview category error."` followed by
  non-JSON text (not wrapped the way a real error response from this
  feed usually is), confirming neither category name exists on this
  feed.
- `category=profile` **succeeds**, real shape:

```json
{
  "SiteKit": {
    "Player": {
      "first_name": "Cayla", "last_name": "Barnes",
      "jersey_number": "3", "position": "RD",
      "height": "5'2\"", "weight": "0",
      "birthdate": "1999-01-07",
      "shoots": "R", "catches": "",
      "bio": "<p>... long HTML bio text ...</p>"
    }
  }
}
```

Three real quirks, all confirmed from this one response and handled by
`sources/pwhl.py`'s `parse_profile_bio`:

- **`height` is a feet-inches STRING** (`"5'2\""`), not a pre-computed
  inches integer the way NHL's `heightInInches` is -- parsed with a
  small regex into total inches (62 here).
- **`weight` of `"0"` is a sentinel for "not recorded," not a real
  0lb weight.** Treated as `null`, never published as a nonsense
  value.
- **Handedness is split into two separate fields**, `shoots` (skaters)
  and `catches` (goalies), where NHL uses one shared `shootsCatches`
  for both roles -- confirmed exactly one of the two is ever non-empty
  for a given real player (Barnes: `shoots: "R"`, `catches: ""`), so
  `parse_profile_bio` picks whichever one is set.

No roster-level bulk bio endpoint exists on this feed the way NHL's
`roster/{team}/current` does -- confirmed by checking the already-cached
bulk `statviewfeed&view=players` response (used for the league peer
table) for any `height`/`weight`/`shoots` keys: zero matches. Every
tracked PWHL player needs her own per-player `profile` call;
`metrics/bio.py`'s `ensure_pwhl_bio` caps this at a small number of
calls per run, same shape as NHL's landing fallback, just for every
tracked player instead of a handful of off-roster ones -- see that
module's docstring for why this converges over several nightly runs
rather than all at once.

**Calls used this probe: 3 of the session's 3 PWHL budget** (2 failed
category guesses, 1 success) -- 0 remaining. Only one PWHL player
(196, Cayla Barnes) has real bio on file this round; the other 20
tracked players stay `null` until a future run's own capped fetch
reaches them.

### 2.17 Team-data task, 2026-12-30 — no standings endpoint exists; derived from `scorebar` instead, and a real conference finding

Three live probes for a dedicated PWHL standings endpoint all failed
to return usable data:

- `?feed=statviewfeed&view=standings` → `{"error":"InvalidView error: standings"}`
  (not a recognized view at all).
- `?feed=modulekit&view=statviewtype&type=standings` → `{"SiteKit":{"Statviewtype":[]}}`
  (recognized, empty).
- `?feed=modulekit&view=standings` → `{"SiteKit":{"Standings":null}}`
  (recognized view, null data -- likely missing a required param that
  wasn't found by inspection; not pursued further, within this task's
  exploratory-call budget).

**`?feed=modulekit&view=scorebar&numberofdaysback=N&numberofdaysahead=N`**
(already confirmed live in earlier probes, never wired into the
pipeline until now) stands in instead. One call, league-wide, any
window: every row is one game, carrying BOTH teams' full identity and
**their current, CUMULATIVE season record** (confirmed live
2026-12-30: `HomeWins`/`HomeRegulationLosses`/`HomeOTLosses`/
`HomeShootoutLosses` and the `Visitor*` equivalents are the exact SAME
values on every row a team appears in across the whole window,
regardless of that specific game's own date -- a running snapshot, not
a point-in-time "record entering this game"):

```json
{
  "ID": "373", "SeasonID": "11", "Date": "2026-12-12", "GameStatus": "4",
  "HomeID": "10", "HomeCode": "DET", "HomeLongName": "Detroit Clutch",
  "HomeDivision": "Western Conference", "HomeGoals": "3",
  "HomeWins": "3", "HomeRegulationLosses": "0", "HomeOTLosses": "2", "HomeShootoutLosses": "0",
  "VisitorID": "16", "VisitorCode": "NY", "VisitorLongName": "New York Sirens",
  "VisitingDivision": "Eastern Conference", "VisitorGoals": "2",
  "VisitorWins": "...", "VisitorRegulationLosses": "...", "VisitorOTLosses": "...", "VisitorShootoutLosses": "..."
}
```

`GameStatus` is the string `"4"` for a finished game (no separate
`gameState`-equivalent flag, same "numeric score vs. literal `-`"
convention `list_finished_game_ids` already used is an equally valid
alternative signal, not used here since `GameStatus` is more direct).

**Real finding that supersedes this doc's and `config/leagues.json`'s
older "no divisions, single 12-team league" assumption**: `HomeDivision`/
`VisitingDivision` now read `"Eastern Conference"`/`"Western Conference"`
for every one of the 12 real teams on file -- the PWHL has split into
two conferences since that assumption was written (still a single
12-team table for ranking purposes; no further division layer
observed within each conference). `config/leagues.json`'s
`league_team_count_note` for PWHL now documents this.

**Derivation, REWRITTEN (PWHL points-rule bug fix, 2026-12-30) -- the
original derivation above (now superseded) had two real bugs, both
confirmed against the league's own published rulebook and fixed:**

1. **Wrong points system.** The original code used the NHL's 2-1-0
   points (2 for any win, 1 for an OT/shootout loss). The PWHL's real
   system, confirmed from the league's own beginners-guide page text,
   is **3-2-1-0**: a regulation win earns 3 points, an overtime-or-
   shootout win earns 2, an overtime-or-shootout loss earns 1, a
   regulation loss earns 0. This silently understated every team's
   real point total whenever it had a regulation win (counted as 2
   points instead of 3) -- the Clutch's own real total was off by
   exactly this much (reported as 8 points; the real figure is 11).

2. **Guessed-at OT losses.** The original code never looked at a
   game's own result at all for win/loss type -- it read each team's
   cumulative `HomeWins`/`HomeRegulationLosses`/`HomeOTLosses`/
   `HomeShootoutLosses` snapshot fields (still real and still returned
   by this feed, described above) directly, then separately marked
   exactly `ot_losses` of a team's most-recent chronological losses as
   `"OTL"` for last-10/streak purposes -- an inference, not a
   per-game fact, and `build_pwhl_recent_results` didn't even attempt
   that correction, always showing a loss as a plain `"L"`.

**The fix** (`sources/pwhl.py`'s `parse_pwhl_standings`,
`build_pwhl_recent_results`) ignores those cumulative snapshot fields
entirely and rebuilds every team's record from its own individual
finished games. `GameStatusStringLong` is the one field that carries
real finish-type information per game -- confirmed observed values:
`"Final"` (regulation), `"Final 1st OT"`/`"Final 2nd OT"`/`"Final 3rd
OT"` (overtime), `"Final SO"` (shootout). `pwhl_game_finish_type`
classifies each row; `_pwhl_team_game_outcome` turns that plus the
real final score into one team's own W/L and finish type for that
game. A row whose `GameStatusStringLong` doesn't match any of the
above is **excluded from standings entirely** (not guessed at) and
recorded in the new top-level `excluded_games` list with its own
`reason` -- `completeness.py`'s `check_team_record_completeness` warns
about it and widens its games-played reconciliation by exactly that
many games, rather than either silently swallowing the gap or failing
closed on a deliberately-flagged exclusion.

Internally, wins are tracked three ways (regulation / overtime-only /
shootout-only) because the league's own tiebreak order needs
"regulation-plus-overtime wins" with shootout wins specifically
excluded (see below); the persisted `ot_wins` field combines overtime
and shootout wins into one number, matching the league's public
four-number record format, RW-OTW-OTL-RL. Losses were never split
internally at all -- no tiebreaker needs them split, and this mirrors
the NHL side's own existing streak-code convention, which already
collapses "O"/"SO" into a single "OT" streak code.

**League rank** uses the PWHL's real tiebreak order (points, then
points % [equivalent to fewer games played], then regulation wins,
then regulation-plus-overtime wins with shootout wins excluded --
corroborated independently via web search, not invented): competition
ranking (`_assign_ranks_with_ties`), so two teams tied on every
computable criterion share the same rank value and carry a `tie_note`
string rather than being arbitrarily broken by goal differential or
team code the way the old, now-removed tiebreak used to. A real
example from the fixture data: SEA and MIN are genuinely tied on
every criterion and both show league rank 1 with a tie note.

A new `as_of_date` parameter lets the whole derivation be re-run as of
a historical date (filtering the game universe to `Date <=
as_of_date` before any aggregation) -- used to reproduce the Clutch's
real state after the 2026-12-19 game (2 regulation wins, 1
overtime-or-shootout loss, 7 points in 3 games, .778 points %,
matching the league's own weekly notebook for that date) as a test
case, not just for the current season-to-date view.

**No team-level rate-stat endpoint** (PP%, PK%, shots for/against per
game, faceoff%) was found for PWHL -- not probed further this round
past the standings dead-ends above, within the exploratory-call
budget. `config/leagues.json`'s `capabilities.team_vitals` is `false`
for PWHL; the team page renders an honest "not available" placeholder
for that whole section rather than a partial or fabricated one.

**Calls used this task: 4 of 8 PWHL budget** (3 failed standings
guesses + 1 successful `scorebar` call) -- 4 remaining, unspent.
`pipeline/tests/fixtures/pwhl/scorebar.json` is a real, trimmed subset
of the live `scorebar` response (every season-11 completed game plus
Detroit's next 6 scheduled games, all 12 real teams represented) --
see `pipeline/tests/fixtures/pwhl/README.md`.

**Points-rule bug fix task (2026-12-30): zero further live calls.**
The fixture above was RE-CUT from the same underlying
`.cache/pwhl-scorebar.json` live capture (no new fetch) -- the
original cut had trimmed out the `GameStatusStringLong` field
entirely, which made it unusable once standings needed to classify
each game's real finish type from that field. Re-cut to every one of
season_id 11's 37 real completed games plus Detroit's 18 real
scheduled games (55 rows), covering all 12 teams, both conferences,
and real examples of every finish type (27 regulation, 6 shootout, 4
overtime). `data/pwhl/det/team_record.json` was recomputed in place
from this same cached data, zero live calls.

PWHL's `gamesummary` box score rows already carry real
`faceoff_wins`/`faceoff_attempts` (not just the percentage) --
confirmed present in the existing `_parse_pwhl_skater_row` code, which
currently computes `faceoff_win_pct` from them and discards the raw
counts. Retaining them would need no new live call for PWHL (unlike
NHL's play-by-play-derived approach above) and could even backfill the
3 existing real PWHL games from already-cached raw bytes at zero live-
call cost -- not implemented this round (see this session's handback).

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
| **Time on ice (per game)** | **yes** | **yes, as of 2026-12-22 (2.11.1/2.11.5)** — a separate `gameshifts` fetch, not the box score |
| TOI (season aggregate) | yes | yes |
| Shot location (x/y, ice position) | yes (play-by-play) | yes (play-by-play) |
| Shot placement *in the net* (glove/blocker/high/low) | **no** (1.10.3) | **no** (2.12.2) |
| Shift-by-shift ice time (for deployment/overlap) | yes, but ~3-4+ week publication lag (1.10.1/1.10.2) | yes, same-day (already ingested, `gameshifts`) |
| Explicit per-period attacking-direction field | yes (`homeTeamDefendingSide`, 1.10.4) | **no** — must be inferred per game/period, unreliable in some games' 3rd periods (2.12.3) |

**Superseded 2026-12-22 (Phase C, 2.11):** the "PWHL skaters have no
per-game TOI" row above was true when this table was written (Phase 0)
but isn't anymore — it lives on a different view (`gameshifts`) than
the box score every earlier probe checked. PWHL skater per-60 rates,
rate-based form, and style archetypes are now real, implemented
capabilities (`config/leagues.json`'s `pwhl.capabilities.rate_form`/
`.style`). Giveaways/takeaways and a wired-up career baseline remain
genuine gaps (no endpoint found for the former; a `seasonstats`
endpoint exists for the latter, see 2.11.3/2.11.4, just not built yet).

**Superseded 2026-12-22 (Phase D, 1.10/2.12):** net placement in the
goal, for either league, is now a confirmed **no**, not an open
question — see the Phase 1 probe report for what this means for the
owner's glove-side/high-low goalie-weakness goal. NHL shift data is
real and accurate but lags ~3-4+ weeks behind the current date, a
material constraint on any "current lines" feature. PWHL's `gameshifts`
has no such lag (same-day) but its shot coordinates need a per-game
empirical direction derivation rather than NHL's explicit field, and
that derivation is less than fully reliable for some games' 3rd
periods.

---

## 4. Rate-limiting / politeness notes

- **Phase D probe, 2026-12-22:** 12 of a 12-call NHL budget, all to
  `api.nhle.com/stats/rest/en/shiftcharts` across 9 different game IDs
  (1 req/sec via `http.py`'s `RateLimitedSession`, honest `USER_AGENT`);
  2 of a 6-call PWHL budget, to `?feed=gc&tab=pxpverbose` for 2 new
  Detroit games. No 429s/5xx. The NHL play-by-play/boxscore detail work
  (1.10.1/1.10.3/1.10.4) and the PWHL game-373 shot detail (2.12.1/
  2.12.2) re-read already-cached raw responses from the Phase 0 probe
  (`.cache/game-pbp.json`, `.cache/game-boxscore.json`,
  `.cache/pwhl-game373-pxp.json`) — zero additional calls for those.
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
- **Phase D follow-up probe, 2026-12-22 (owner-authorized, separate
  from the budget above):** 2 of an authorized 4-call NHL budget, to
  `nhl.com/scores/htmlreports/<season>/{TH,TV}<gameId>.HTM` for game
  2026020417 (Nov 28) — see 1.10.2 for the shift-chart lag this was
  probing a fallback for. Plain GETs, honest `USER_AGENT`, no browser
  headers; both returned 200 OK, no block/403/captcha. Confirmed the
  real, public, no-auth HTML shift reports parse cleanly and reconcile
  exactly to this game's already-ingested boxscore TOI (Ben Chiarot:
  28 shifts, 1478s both ways) — a viable NHL shift-data fallback for
  games the primary `shiftcharts` API hasn't published yet, **not yet
  wired into the pipeline** (Phase 3, linemates/deployment, is not
  built this round — see docs/METRICS.md's "Shot-location zones"
  section for what WAS built, Phase 2 only). **UPDATE, Phase 3 live
  rollout, 2026-12-22: this same endpoint now 404s for every game
  tried, including this exact game id** — see 1.10.5 for the full
  zero-call diagnosis and conclusion (dead, not salvageable this round).
- **Phase 3 live rollout (NHL shift ingestion), 2026-12-22,
  owner-authorized, 60-call cap for the whole task (counting failed and
  diagnostic calls, per owner direction after an overage — see below):**
  62 calls total, 2 over the authorized cap (owner-accepted after the
  fact; the cap is now tracked as a running tally across the whole
  task going forward, not reset per invocation). Breakdown: 6 (first
  batch, found the game-066 reconciliation miss), 1 (diagnosed that
  miss to one isolated player, Ben Chiarot, 84s — cause not pinned down
  further, not retried), 8 (a batch attempt that crashed on an
  unhandled 404 from the HTML fallback — this exposed and got a real
  code fix, `ingest_team_shifts` now catches `requests.RequestException`
  per-game instead of crashing the whole run), 1 (a raw, out-of-pipeline
  GET confirming the 404's exact shape for 1.10.5's diagnosis), 46 (the
  corrected re-run, which wrote 14 more real games via `shiftchart_api`
  and surfaced the other 16 of 17 total HTML-fallback 404s — the batch
  had already found 1 of them before the crash). **Result: 18 of 36
  real Detroit games this season now have real shift data** (all via
  `shiftchart_api`, 0-second reconciliation on every one); 1 game
  (2026020066) is a reconciliation miss, correctly withheld; 17 games
  are unavailable because the only fallback for the shift-chart API's
  real coverage gaps is now dead (1.10.5). No 429s/5xx/blocks — every
  failure was either a clean reconciliation mismatch or a clean 404.
- Also 2 of the original 6-call PWHL budget (games 370/386's
  `pxpverbose`), used for the goal-anchored/shot-median coordinate-
  orientation re-analysis (2.12.3) requested as a specific follow-up —
  bringing the PWHL probe total to 4 of 6 authorized calls, still
  under budget.
- **Phase 2 implementation (shot-location zones), 2026-12-22,
  owner-authorized live backfill:** ~38 live calls to
  `api-web.nhle.com/v1/gamecenter/<id>/play-by-play` — 1 schedule call,
  2 new-game boxscore calls (2 real games had finished since the Phase
  0/D probes), 36 play-by-play calls (one per finished DET game,
  idempotent per `ingest_team_shots`'s own on-disk check), plus a
  handful of league-wide peer-table refresh calls. Well inside the
  80-call NHL backfill budget authorized for this task. Career-baseline
  refetches for 30 players were attempted and failed (non-blocking,
  see `metrics/career.py`) only because the live run's own
  `--max-calls` cap was hit before reaching them — not a sign of a
  broken endpoint; the existing real baseline files were untouched on
  disk and recovered with zero further live calls via `wingdex-pipeline
  migrate-career-baselines` (pure offline `schema_version` bookkeeping,
  13→14 bridge) followed by an offline recompute of player
  metrics/team summary.
