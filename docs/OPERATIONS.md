# Operations: the nightly/manual refresh

`scripts/refresh.sh` is the one script that updates everything: it fetches
new finished games for both leagues, recomputes derived data, rebuilds the
static site into a staging directory, smoke-checks it, and atomically swaps
it into `site/dist/` -- only on success. The owner runs it by hand to force
an update; a scheduler (launchd on macOS, cron/systemd on Linux, or
`.github/workflows/nightly.yml` on GitHub Actions) runs the exact same
script every night. See `docs/PAGES-LAUNCH.md` for the GitHub Actions
workflow's own design and the owner's manual launch steps.

Nothing below assumes macOS or a TTY except the launchd-specific section,
which says so explicitly.

## Running it manually

```sh
./scripts/refresh.sh                       # both leagues, normal caps
./scripts/refresh.sh --league nhl           # just the Red Wings
./scripts/refresh.sh --dry-run              # zero live calls -- print the plan and exit
./scripts/refresh.sh --no-build             # refresh data only, skip the site build/swap
./scripts/refresh.sh --force                # bypass the min-hours-between-refreshes gate
./scripts/refresh.sh --catch-up             # use each league's larger catch-up call cap
./scripts/refresh.sh --rollback             # swap site/dist/ and site/dist.prev/ back
./scripts/refresh.sh --canary                # reachability probe only -- see below
./scripts/refresh.sh --help
```

It can be run from any working directory -- it resolves its own location
and finds the repo root from there, the same way under a scheduler's
minimal environment as from an interactive shell.

**Forcing an update right now:** `./scripts/refresh.sh --force`. Without
`--force`, a run started less than `min_hours_between_refreshes` (6, by
default -- see `config/refresh.json`) after the last run's own start
timestamp is skipped (exit 0, not a failure -- see "Exit codes" below).

**Catching up after a multi-day gap:** `./scripts/refresh.sh --catch-up
--force` -- uses each league's `catchup_max_calls` instead of
`normal_max_calls` (see "Call budget derivation" below), since a longer gap
since the last successful refresh means more newly-finished games to
ingest in one run. `--catch-up` does not imply `--force` or vice versa --
pass both if the last run was also too recent to otherwise proceed.

**Rolling back a bad build:** `./scripts/refresh.sh --rollback` swaps
`site/dist/` and `site/dist.prev/` back (so whichever was live before the
last successful swap becomes live again) and exits. It fails closed with
exit 7 if there is no `site/dist.prev/` to roll back to. Running
`--rollback` twice in a row just swaps back again (a toggle) -- it is not
a deep history, only "the one before this one."

**Checking whether a host can even reach the feeds, before spending real
call budget:** `./scripts/refresh.sh --canary` makes **at most one** live
HTTP request per requested league -- the cheapest documented fetch each
league has (NHL: `club-schedule-season/{team}/now`; PWHL: `scorebar`) --
and reports the raw HTTP status and the exact User-Agent string sent for
each, then exits. It writes nothing to `data/` except the status file
(`data/last-refresh.json`, which gains a `canary`/`canary_results` block
instead of its normal `leagues`/`build`/`swap` content -- see "Reading the
status file" below), never touches games/peers/players, never builds or
swaps the site, and ignores `--force`/`--catch-up`/`--dry-run`/
`--no-build` and the min-hours-between-refreshes gate entirely (a canary
is a deliberate, explicit probe -- it must never be silently skipped). A
blocked or erroring response (403, a rate limit, a 5xx) is reported once,
never retried -- retrying a host that just said no would be rude, and
defeats the point of a cheap, honest probe. This exists specifically for a
brand-new CI environment (see "A future GitHub Actions job" below): run
this once by hand (`workflow_dispatch` with `mode: canary`) before ever
trusting a scheduled job with a real `run --source live`, in case the
league's feed silently blocks the runner's cloud IP range -- a real risk
an unofficial, undocumented API gives no advance warning about. Exit code
0 means every requested league's feed answered with a 2xx; exit 1 means at
least one didn't (blocked, erroring, or unreachable) -- see "Exit codes"
below for how to tell those two failure shapes apart in the status file.

## Prerequisites

- `uv` (manages the pipeline's Python environment) and `node`/`npm` (builds
  the site) must be resolvable on `PATH`. `refresh.sh` augments `PATH` with
  the usual Homebrew (Apple Silicon and Intel), `~/.local/bin`, `~/.cargo/bin`,
  and nvm-default locations as a fallback for a scheduler's minimal
  environment, but if none of those apply to your setup and the tools
  genuinely aren't reachable, it fails closed (exit 4) with a clear message
  rather than guessing further.
- `site/` must already have its dependencies installed (`cd site && npm
  ci`) -- `refresh.sh` does not run `npm ci` itself (slow, and a dependency
  install is a deliberate, occasional step, not a nightly one).
- `pipeline/` must already have its dependencies installed (`cd pipeline &&
  uv sync --extra dev`) -- `uv run --project pipeline ...` will otherwise
  resolve a fresh venv on first use, which is harmless but slower than
  having it ready ahead of time.

## What it does, in order

1. Refuses to run as root; resolves the repo root from its own path; sets
   up `PATH`; fails closed if `uv`/`node`/`npm` can't be found.
2. Acquires a single-instance lock (`.refresh.lock/`, gitignored) -- a
   second concurrent invocation (manual while a scheduled one is running,
   or vice versa) exits cleanly (exit 0) rather than racing the first.
   Detects and clears a stale lock left by a crashed/killed prior run
   (the recorded pid isn't actually running).
3. Validates `config/refresh.json` against `config/refresh.schema.json`
   (see `pipeline/wingdex_pipeline/refresh_config.py`) -- an invalid
   config fails closed (exit 5) before anything else happens.
4. Checks the minimum-hours-between-refreshes gate (bypassed by `--force`).
   Prints a loud warning (never blocks) if `config/contact.json`'s
   User-Agent contact URL is still the placeholder -- see "User-Agent
   contact" below.
5. For each requested league (both, by default): runs `wingdex-pipeline run
   --league <league> --source live --team <team> --max-calls <cap>`, which
   covers ingestion, the offline recompute (per-player metrics, team
   summary), completeness invariants, and schema validation -- all in one
   step, since that's what `run` already does end to end (see
   `pipeline/wingdex_pipeline/cli.py`). Each league run itself first checks
   a cheap gate (any newly-finished game, or an NHL game still awaiting
   shift data) and runs either a light pass (team-record/standings only) or
   the full pass -- see "Game-gated refresh" below. A failure in one league
   is recorded and the other league still runs; the overall run is only
   marked partial/failed at the end, never aborted early over one league.
6. Unless `--no-build`: builds the site into `site/dist.staging/`,
   smoke-checks it, and atomically swaps it into `site/dist/` (keeping
   exactly one previous build at `site/dist.prev/`) -- only if the build
   and the smoke check both succeeded. If either failed, the live
   `site/dist/` is left completely untouched.
7. Writes `data/last-refresh.json` (gitignored) and rotates
   `logs/refresh-*.log` files older than `log_retention_days`.
8. On a non-ok outcome: writes `logs/LAST-FAILURE.txt` and, on macOS only,
   fires a local notification via `osascript` (no network, no secrets, no
   email/webhook/Slack integration -- see `CLAUDE.md`'s standing rules).
   On a fully-ok outcome, removes `logs/LAST-FAILURE.txt` if present.

## Game-gated refresh

Added 2026-12-30 so a nightly schedule doesn't burn calls in the offseason
or on a night with nothing new to report. Each league's `wingdex-pipeline
run` gates itself right after its own (already-required, minimum-cost)
schedule fetch:

- **"Something new" for NHL** = any newly-finished game since the last
  ingest, **or** any previously-ingested game still awaiting shift data
  that's eligible for a retry (see the bounded-retry rules below). If
  neither is true: run only the **light pass** (refresh team-record/
  standings off the schedule already just fetched) and skip the league-wide
  peer-table refresh, bio fetches, and career-baseline checks entirely --
  none of those run inside the light branch at all, not just "run and find
  nothing to do."
- **"Something new" for PWHL** = any newly-finished game. PWHL has no
  multi-run "awaiting shift data" limbo to retry: `gameshifts` is fetched
  and resolved (successfully, or permanently marked unavailable) in the
  same run that ingests a game's base document, never retried in a later
  run -- confirmed by reading `enrich_pwhl_games_with_shifts`. So PWHL's
  gate is simply "did this run ingest any new game."
- **Bounded NHL shift retry.** The NHL shift-chart API lags live games by
  roughly 3-4 weeks (`docs/DATA-SOURCES.md` 1.10.2), and the old HTML-report
  fallback is confirmed dead (always 404s). Retrying every still-awaiting
  game, every single night, forever, would slowly accumulate wasted calls
  as the season goes on. `config/refresh.json`'s NHL-only `shift_retry`
  block bounds this: at most `max_games_per_run` eligible games are
  retried per run (oldest game date first), and a game stops being retried
  at all once it's older than `max_age_days` (it's logged as "given up," not
  silently dropped). Both are first-pass, owner-tunable values -- see that
  config block's own comment.
- **A scheduled "extra slot" is harmless by construction**, not because
  `refresh.sh` has any special-case logic for it: `config/refresh.json`'s
  top-level `scheduled_times` (default: just `["04:30"]`) only matters to
  `scripts/install-launchd.sh`, which turns it into one
  `StartCalendarInterval` entry per time (an `<array>` of them once there's
  more than one). A second slot landing on a quiet night just runs the
  light pass and exits -- the harmlessness comes entirely from the gate
  above, already explained.
- Every run records which gate fired (`"gate": "light"` or `"gate":
  "full"`), plus `games_shifts_deferred`/`games_shifts_given_up` (NHL only),
  in `data/last-refresh.json` -- see "Reading the status file" below.

### Gate staleness floor (both leagues are tracked-team-only)

Added 2026-12-30 (gate-semantics task). Both gates above are entirely scoped
to the **tracked team's own schedule** -- a new/awaiting Detroit game for
NHL, a new Clutch game for PWHL -- never anything league-wide. That's fine
for the tracked team's own stats, but the **league-wide peer table** (the
position-pool percentiles every player on the site is ranked against) is
only ever refreshed during a full pass. If the tracked team goes quiet for
a while (a bye week, an All-Star break) while the rest of the league keeps
playing, that peer table would otherwise sit stale indefinitely -- nothing
in the gate above would ever notice, because nothing about it looks past
the tracked team's own games.

`config/refresh.json`'s top-level `max_days_since_full_refresh` (default:
`2`, PROPOSED) fixes this: `scripts/refresh.sh` passes
`--max-days-since-full-refresh <N>` to **both** leagues'
`wingdex-pipeline run` (unlike `shift_retry`, which is NHL-only). Each
league's gate checks its own league-wide peer file's `generated_at`
timestamp (`peers.py`'s `league_peer_table_is_stale` -- that field is only
ever written during a full pass, since the light pass skips
`refresh_league_peers`/`refresh_pwhl_league_peers` entirely, so it's
already exactly the "when did we last actually refresh this" signal,
with no new marker file needed) and forces a full pass once that
timestamp is at least `N` days old, even with zero new tracked-team games.
Omitting the config field (or passing nothing) disables this floor
entirely -- the original new-game-only gate, unchanged.

## Team-record reconciliation

Also added 2026-12-30. `check_team_record_completeness`
(`pipeline/wingdex_pipeline/completeness.py`) compares the standings
snapshot one fetch returns against the games another fetch (or an earlier
run) already ingested -- if a game finishes in the gap between those two
fetches within the same run, the two can transiently disagree even though
nothing is actually wrong. `cli.py`'s `run`/`run_pwhl` handle this as:

1. Run the check once, right after team-record data is fetched and
   written.
2. On a mismatch: re-run the ingest (and re-fetch standings, and rebuild
   team-record) once, then re-check.
3. If it now passes: outcome `"retried_ok"` -- still a fully successful run
   (exit 0), just noted as having needed one retry.
4. If it still mismatches after that one retry: outcome
   `"persisted_mismatch"`. The run still **publishes** (every document on
   disk is individually schema-valid; nothing here fails closed) but
   `refresh.sh` records that league's outcome as `"partial"` rather than
   `"ok"` -- the same bucket already used for "one league failed" (see
   "Exit codes" below), reusing existing severity semantics rather than
   inventing a softer one. The next run re-checks from scratch; this never
   weakens `check_team_record_completeness` itself.

`data/last-refresh.json`'s `reconciliation` field per league is one of
`"ok"` (check passed first try), `"retried_ok"`, or `"persisted_mismatch"`.

## User-Agent contact

`http.py`'s honest `USER_AGENT` string embeds a contact URL from
`config/contact.json` (`user_agent_contact_url`) -- so anyone operating an
NHL/PWHL endpoint who notices this traffic has a real way to reach the
operator, per this project's API-politeness rule. **As of this writing that
field is still the placeholder** (`config/contact.json`'s own `$comment`
explains the self-referential check: it counts as "still the placeholder"
exactly when it equals that same file's `placeholder_contact_url`). Two
independent layers both reflect this, deliberately never blocking a
by-hand pipeline run:

- Every `RateLimitedSession` construction (i.e. every live-source build,
  anywhere, not just via `refresh.sh`) prints one warning to stderr via
  `http.py`'s own `_warn_if_placeholder_contact()`.
- `scripts/refresh.sh` prints the same warning once per run, before doing
  any real work, via `python -m wingdex_pipeline.contact_config --check`.

**`scripts/install-launchd.sh` is the one place that actually refuses**,
rather than just warning: it runs that same `--check` before ever asking
for confirmation, and exits 1 if the contact is still the placeholder,
since an unattended nightly job making real live calls is exactly the case
where an unreachable contact matters most. A by-hand `refresh.sh` run is
left to the owner's judgment.

**What the owner needs to supply:** replace `config/contact.json`'s
`user_agent_contact_url` with a real, resolving URL -- a project page, an
issue tracker, a contact form. No personal name or email address, per this
project's no-secrets-in-the-repo rule.

## The staging-build filesystem finding

Astro's `astro build --outDir <dir>` moves built files into place with a
filesystem rename internally. Confirmed directly while building this
script: that **fails with `EXDEV` ("cross-device link not permitted")**
when `<dir>` is on a different filesystem/volume than the site directory --
e.g. plain `/tmp` on macOS, which is typically a separate volume from a
project checked out elsewhere. `refresh.sh` sidesteps this by always
staging at `site/dist.staging/` (a sibling of `site/dist/`, guaranteed to be
on the same filesystem) rather than needing a "build in place and copy"
fallback.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success, OR a clean no-op: lock held by another instance, min-hours-between-refreshes not elapsed, `--dry-run` finished, or `--rollback` succeeded. Never treated as a failure by a scheduler. |
| 1 | One or more requested leagues failed, the build/smoke-check/swap step failed, or a league's team-record reconciliation mismatch persisted after one retry (see "Team-record reconciliation" above). `data/last-refresh.json`'s `outcome` says `"partial"` (some of what was requested succeeded) or `"failed"` (none of it did). **Under `--canary`:** at least one requested league's probe did not get a 2xx (blocked, erroring, or unreachable -- see `canary_results` in the status file for which, and its real HTTP status if one came back). |
| 3 | Refused: running as root. |
| 4 | Refused: a required tool (`uv`, `node`, or `npm`) is not on `PATH`. |
| 5 | Refused: `config/refresh.json` is missing or fails schema validation. |
| 7 | `--rollback` was requested but there is no `site/dist.prev/` to roll back to. |
| 64 | Command-line usage error (unknown flag, missing value, unknown `--league` value). |

## Reading the status file

`data/last-refresh.json` (gitignored -- regenerated every run) is the
machine-readable summary of the most recent run:

```json
{
  "start": "2026-12-25T04:30:01Z",
  "end": "2026-12-25T04:31:40Z",
  "outcome": "ok",
  "dry_run": false,
  "catch_up": false,
  "canary": false,
  "canary_results": null,
  "leagues": {
    "nhl": {
      "ran": true,
      "outcome": "ok",
      "calls_used": 31,
      "max_calls": 70,
      "games_ingested": 1,
      "games_unavailable": 0,
      "fail_step": null,
      "gate": "full",
      "reconciliation": "ok",
      "shifts_deferred": 0,
      "shifts_given_up": 0,
      "appearance_unknown_toi_count": 0
    },
    "pwhl": {
      "ran": true,
      "outcome": "ok",
      "calls_used": 9,
      "max_calls": 22,
      "games_ingested": 0,
      "games_unavailable": 0,
      "fail_step": null,
      "gate": "light",
      "reconciliation": "ok",
      "shifts_deferred": null,
      "shifts_given_up": null,
      "appearance_unknown_toi_count": 0
    }
  },
  "build": { "ran": true, "outcome": "ok", "fail_step": null },
  "swap": { "outcome": "ok" }
}
```

A league not requested this run (`--league nhl` was passed) shows
`"ran": false, "outcome": "skipped"` with every numeric field `null`. `
games_unavailable`: for NHL, the count of games whose shift data wasn't
available this run (see `docs/DATA-SOURCES.md` 1.10.2 on the shift-chart
publication lag -- this is expected to be non-zero some nights, not a
bug); for PWHL, the count of games whose `gameshifts` fetch failed this
run. `gate` is `"light"` or `"full"` -- see "Game-gated refresh" above.
`reconciliation` is `"ok"`, `"retried_ok"`, or `"persisted_mismatch"` -- see
"Team-record reconciliation" above. `shifts_deferred`/`shifts_given_up`
are NHL-only (`null` for PWHL, which has no equivalent retry concept) --
the counts of awaiting-shift games pushed to a later run vs. given up on
entirely this run, per the bounded-retry rules above. `fail_step` is a
short machine string (currently just
`"pipeline_run"` or `"build_or_smoke_check"`) naming which step failed,
`null` when that component succeeded or didn't run.
`appearance_unknown_toi_count` (Adolfsson reconciliation-crash fix,
2026-12-30): how many (player, game) appearances were counted this run
via `completeness.py`'s "appearance with unknown TOI" exception (module
docstring item 2) -- a skater the league's own peer table credits with
a game our own shift data has no usable row for (confirmed real,
2026-12-30: Jessica Adolfsson, PWHL game 398). Never fails the run;
normally `0`. Full per-player/per-game detail is in that run's own log
file (one WARNING line per flagged appearance, printed from inside
`compute_and_write_player_metrics`) and in the pipeline's own
`--json-summary` output (`appearance_unknown_toi`, a list of
`{role, player_id, name, game_id}` objects) -- not duplicated in this
status file, which only ever carries the count.

**A `--canary` run's status file looks different on purpose:** `canary`
is `true`, `canary_results` carries one block per requested league
(`{"ok": bool, "http_status": int|null, "error": string|null}` --
`http_status` is the raw status GitHub Pages/the league's own host sent
back when one came back at all, `null` when the request never got a
response), and `leagues`/`build`/`swap` all stay in their normal
"didn't run" shape (`"ran": false`, every numeric field `null`,
`"outcome": "skipped"`) -- a canary never touches games/peers/players
and never builds or swaps the site, so there is nothing real to report
there. `outcome` at the top level is `"ok"` only if every requested
league's `canary_results[...]  .ok` is `true`; otherwise `"failed"`
(never `"partial"` -- a canary either reached every requested league or
it didn't, there is no partial state for a probe this small).

```sh
jq '.canary_results' data/last-refresh.json      # after a --canary run
```

**`calls_used` is read from a DIFFERENT, more durable source than the
rest of this block** (crash-accounting task, 2026-12-30): every other
field above comes from the pipeline's own `--json-summary <file>`,
which is written ONLY at the end of a successful run -- a run that
crashes partway through (an uncaught exception, e.g. a real
`CompletenessError`) never writes it, so before this task ALL of a
failed league's fields, including `calls_used`, showed up blank/null.
`calls_used` specifically is now read from a SEPARATE file,
`--call-count-file <file>`, which `http.py`'s `RateLimitedSession`
overwrites with the running total after every single live call it
makes (successful or not) -- see that class's `call_count_path`
parameter. `refresh.sh` reads this file unconditionally, regardless of
whether the pipeline process itself exited zero or non-zero, so a
league that crashed after spending (say) 17 of its budget still
reports `"calls_used": 17` instead of `null` -- the one number that
really matters for "how much of this league's budget did a failed run
actually burn" is never silent now, even though the rest of that
league's block (games ingested, gate, etc.) is still `null`/`"fail_step":
"pipeline_run"` on a crash, since those genuinely have no other source.

```sh
jq . data/last-refresh.json                      # pretty-print the whole thing
jq '.leagues.nhl.calls_used' data/last-refresh.json
jq '.outcome' data/last-refresh.json
```

## Reading the logs

- `logs/refresh-YYYYMMDD.log` (gitignored) -- one file per calendar day
  (UTC), every line timestamped, both a manual and a scheduled run on the
  same day append to the same file. Rotated (deleted) past
  `log_retention_days` (30, by default) at the start of every run.
- `logs/LAST-FAILURE.txt` (gitignored) -- exists only when the most recent
  run's outcome wasn't `"ok"`; removed automatically on the next fully-ok
  run. A quick way to check "is anything currently broken" without reading
  a full log file.
- Under launchd specifically, `logs/launchd-stdout.log` /
  `logs/launchd-stderr.log` additionally capture the raw process
  output launchd itself sees -- a strict superset of (duplicate of) what
  `refresh.sh`'s own dated log already has, kept separate so a launchd-level
  problem (the script failing to even start) is visible somewhere even if
  `refresh.sh` never got far enough to write its own log.

## Call budget derivation

`config/refresh.json`'s own `_comment_calls` fields carry the authoritative,
per-field derivation (read those first if the numbers below ever need
re-deriving against a code/API change) -- this is the same accounting,
summarized:

Re-derived 2026-12-30 to account for team-record calls (previously
undocumented) and the new NHL shift-retry headroom -- see the
game-gated-refresh section above. **On a light-pass run** (nothing new),
actual usage is far below any of this: just the schedule call plus the
team-record fetch, 2-3 calls total.

**NHL**, per `wingdex-pipeline run --league nhl --source live` (full pass):

| Call | Count | Source |
|---|---|---|
| Schedule (`club-schedule-season`) | 1 | fixed, every run |
| Team-record (standings `standings/now` + `team/summary`) | 2 | fixed, every run -- `metrics/team_record.py` |
| League-wide peer refresh (`skater/summary` + `skater/realtime`, paginated at 100 rows/call + `goalie/summary`) | 19 (9 + 9 + 1) | fixed, every FULL-pass run -- `docs/DATA-SOURCES.md` 1.5 |
| Bio fetch (one roster call + up to `NHL_MAX_LANDING_CALLS_PER_RUN`=7 per-player landing fallbacks) | up to 8 | fixed, every FULL-pass run while any tracked player's bio is still missing -- `metrics/bio.py` |
| Shift-retry headroom (bounded awaiting-shift retries) | up to ~5 | `shift_retry.max_games_per_run`=5 x 1 call each -- `config/refresh.json`'s `shift_retry` block. **Was up to ~10 (2 calls/attempt) before 2026-12-30's NHL-shift-retry task removed the legacy HTML-report fallback from this retry path entirely** (confirmed dead, `docs/DATA-SOURCES.md` 1.10.5/1.10.6) -- a retried game now costs 1 call (the shift-chart attempt) instead of 3 (that attempt plus 2 guaranteed-404 HTML fetches, home + visitor), so this headroom simply halved; `normal_max_calls`/`catchup_max_calls` below were NOT reduced to match (the lower real usage is pure extra safety margin under the existing caps, not something this task was asked to re-tune). |
| Per NEW finished game: boxscore + play-by-play (shots) + shift chart | 3/game | `docs/DATA-SOURCES.md` 1.2/1.4/1.10.1 -- not double-counted with shift-retry headroom above (a brand-new game's own first shift-chart attempt is this 3, not that ~5) |
| Career-baseline fetch (new skater: summary+realtime; new goalie: summary) | 2 or 1 per new/rebuilt player | normally ~0/night (immutable within a season -- see `metrics/career.py`); spikes at season rollover or a `schema_version` bump. **Run `uv run wingdex-pipeline migrate-career-baselines` before a schema bump to avoid this spike eating into the night's call cap** (see `docs/CLI.md`). |

`normal_max_calls: 70` covers the ~30 fixed overhead (schedule 1 + team-
record 2 + peer refresh 19 + bio up to 8), the (now smaller, ~5) shift-
retry headroom, several new games (3 each), HTTP retry/backoff headroom
(`http.py`'s `RateLimitedSession` counts a retried attempt as a call),
and a couple of incidental new-player career fetches. `catchup_max_calls:
165` covers the same overhead plus roughly a 10-missed-game backlog (30
calls), a larger shift-retry catch-up, and a fuller career-fetch catch-up.

**PWHL**, per `wingdex-pipeline run --league pwhl --source live` (full pass):

| Call | Count | Source |
|---|---|---|
| Season list + team resolution + schedule | 3 | fixed, every run -- `docs/DATA-SOURCES.md` 2.1-2.3 |
| Team-record (scorebar-derived standings) | 1 | fixed, every run -- `metrics/team_record.py` |
| League-wide peer refresh (skaters + goalies, `limit=500`, one call each -- no pagination cap, unlike NHL) | 2 | fixed, every FULL-pass run -- `docs/DATA-SOURCES.md` 2.6/2.7 |
| Bio fetch (up to `PWHL_MAX_PROFILE_CALLS_PER_RUN`=3 per-player profile calls -- no roster-level bulk endpoint exists) | up to 3 | fixed, every FULL-pass run while any tracked player's bio is still missing -- `metrics/bio.py` |
| Per NEW finished game: `gamesummary` + `gameshifts` + shot events | 3/game | `docs/DATA-SOURCES.md` 2.4/2.11.1/2.13 |

No PWHL career baseline exists yet (`capabilities.career` is `false`), so
there's no equivalent rollover/schema-bump spike to budget for; PWHL also
has no NHL-style multi-run shift-retry concept (see "Game-gated refresh"
above), so no equivalent headroom line either. `normal_max_calls: 22`
covers the ~9 fixed overhead (season+team+schedule 3 + team-record 1 +
peer refresh 2 + bio up to 3), several new games, and retry headroom.
`catchup_max_calls: 42` covers roughly an 8-missed-game backlog (24 calls)
on top of that.

**Both leagues' caps stay well under `http.py`'s own hard
`DEFAULT_MAX_CALLS_PER_RUN=300` ceiling**, which remains in force as the
final backstop regardless of what's configured in `config/refresh.json` --
a config mistake that set a cap too high still can't make a single run
hammer the API past that absolute limit.

## Scheduling

### macOS: launchd (recommended on a Mac)

```sh
./scripts/install-launchd.sh      # prints exactly what it will do, asks y/N
./scripts/uninstall-launchd.sh    # removes it cleanly
```

Both scripts refuse to run as root, print the absolute paths and schedule
before doing anything, and use the modern `launchctl bootstrap`/`bootout`
commands (not the deprecated `load`/`unload`). Neither script runs
`refresh.sh` itself as part of installing -- `RunAtLoad` is `false`, so
installing it does not trigger an immediate run.

**`install-launchd.sh` refuses to install while the User-Agent contact is
still a placeholder** -- see "User-Agent contact" above. Fix
`config/contact.json` first; the installer tells you this explicitly and
exits without touching `~/Library`.

**Scheduled times** come from `config/refresh.json`'s `scheduled_times`
(default: just `["04:30"]`) -- `install-launchd.sh` reads it and builds one
`StartCalendarInterval` entry per time (an `<array>` of them once there's
more than one, e.g. adding `"23:30"` for a same-night update after a late
game). Applying a config change to an already-installed LaunchAgent is
**not retroactive** -- re-run `install-launchd.sh` after editing
`scheduled_times` to pick it up.

**What launchd does and does not guarantee:** a `StartCalendarInterval` job
that was missed because the Mac was asleep **does** run once the Mac wakes
up -- launchd remembers it was missed. launchd does **not** wake a sleeping
Mac just to run a job on time. If the Mac is reliably asleep every night at
its scheduled time(s), the refresh will run shortly after it's next awake
instead (still gated by the normal min-hours check, so this is
self-limiting, not a pile-up risk).

Check on it any time:

```sh
launchctl print "gui/$(id -u)/com.wingdex.refresh"   # status, last exit code, next scheduled run
tail -f logs/refresh-$(date -u +%Y%m%d).log           # today's run, live
```

### Linux: cron

```cron
# crontab -e
30 4 * * * /absolute/path/to/wingdex/scripts/refresh.sh >/dev/null 2>&1
```

(`refresh.sh` already tees its own output to `logs/refresh-YYYYMMDD.log`,
so redirecting cron's own copy to `/dev/null` just avoids a duplicate mail-
on-every-run that most cron setups default to; drop the redirect if you'd
rather have cron mail you its raw output too.)

Unlike the launchd installer, cron/systemd don't read `config/refresh.json`'s
`scheduled_times` automatically -- for an extra slot here, just add a
second `crontab` line (or `OnCalendar=` entry below) at the time you want;
the game-gated refresh itself is what makes that harmless on a no-news
night, the same as for launchd.

### Linux: systemd (service + timer), an alternative to cron

```ini
# /etc/systemd/system/wingdex-refresh.service
[Unit]
Description=wingdex nightly refresh

[Service]
Type=oneshot
ExecStart=/absolute/path/to/wingdex/scripts/refresh.sh
```

```ini
# /etc/systemd/system/wingdex-refresh.timer
[Unit]
Description=Run wingdex-refresh.service nightly at 04:30

[Timer]
OnCalendar=*-*-* 04:30:00
Persistent=true

[Install]
WantedBy=timers.target
```

`Persistent=true` is systemd's equivalent of launchd's "run a missed job
after waking up" behavior above. Enable with
`systemctl enable --now wingdex-refresh.timer` (as a user unit under
`~/.config/systemd/user/` instead, with `systemctl --user enable --now
...`, if you'd rather not run it as root/system-wide).

### GitHub Actions (`.github/workflows/nightly.yml`)

Nothing in `scripts/refresh.sh` assumes macOS or a TTY, specifically so a
GitHub Actions workflow can call it directly rather than needing a
parallel implementation -- `.github/workflows/nightly.yml` does exactly
that: checks out the public repo, restores pipeline state from the
private companion repo (see "State design" below), installs `uv`/Node,
runs `scripts/refresh.sh` with the chosen mode's flags, deploys the built
site to GitHub Pages on success, and saves state back. See
`docs/PAGES-LAUNCH.md` for the owner's one-time setup steps, the
workflow's own trigger/permission/guard design, and what each failure
mode looks like in practice. **Note that this supersedes the `data`-branch
publish plan `docs/ROADMAP.md` originally sketched** -- the owner decided
on a private companion repo instead (not a branch of the same public
repo); `docs/ROADMAP.md`'s "Provenance" section has been updated to match.

## State design: the private companion repo

`data/nhl/` and `data/pwhl/` are gitignored in the public repo (by
design -- see `docs/ARCHITECTURE.md`), but a GitHub Actions runner starts
every run from a **clean checkout with no prior `data/`** -- without
somewhere to persist it, every single run would have to re-fetch every
game of the season from scratch, which blows through any sane call
budget almost immediately. `scripts/state-restore.sh` /
`scripts/state-save.sh` / `scripts/state-init.sh` exist to solve exactly
that, against a small, **private** companion git repo the owner creates
separately (see `docs/PAGES-LAUNCH.md`'s setup steps) -- never the public
`wingdex` repo itself.

**What persists (restored before a run, saved back after):** everything
under `data/nhl/` and `data/pwhl/` -- games, shots, shifts, peer tables,
player documents (the site's actual published data), bio, career
baselines, team_summary/team_record. All of it needs to survive between
runs: a "light" game-gated-refresh night (see "Game-gated refresh" above)
touches only `team_record.json` and reads the peer table/player
documents to build the site -- if those didn't persist, a light-pass
night would have nothing to serve.

**What does NOT persist (because it's fully, deterministically rebuilt
every run from files already in the public repo):** `data/schema/`
(committed to the public repo already -- the pipeline/site contract),
`data/league_capabilities.json` and `data/labels.json` (republished
verbatim from `config/leagues.json`/`config/labels.json` at the top of
every `run`/`run_pwhl`, regardless of what's on disk), and
`data/last-refresh.json` (this run's own operational status report --
meaningful only for the run that wrote it, never carried forward).
`state-restore.sh`/`state-save.sh` touch only the `nhl/` and `pwhl/`
subtrees of `data/` for exactly this reason -- never the top-level files
above, which belong to the public checkout.

**One commit, always replaced -- not a growing history.** Each save is a
**fresh orphan commit** (`state-save.sh`) force-pushed over whatever was
on the branch before. This was a deliberate choice between the two
designs the task that built this considered (a nightly snapshot commit
with a periodic history squash, vs. an orphan commit every night) --
orphan-per-save won because every file this pipeline writes already
carries its own `source_endpoint`/`fetched_at`/`raw_response_hash`
provenance *inside the JSON itself* (see `docs/ROADMAP.md`
"Provenance") -- nobody needs the companion repo's own git history to
answer "where did this number come from," so keeping that history around
would cost real disk for zero benefit. The practical effect: this repo's
size on disk stays close to `data/{nhl,pwhl}/`'s own live size
indefinitely. It never compounds the way a real "append a commit every
night forever" scheme would.

**Real measured sizes (2026-12-30, this season so far: 40 of 82 NHL
games played, 5 of 30 PWHL games played):**

| | NHL (`data/nhl/`) | PWHL (`data/pwhl/`) |
|---|---|---|
| Total so far | 8.2 MB | 2.0 MB |
| `det/games/` | 480 KB (40 files, ~12 KB avg) | 60 KB (5 files) |
| `det/shots/` | 1.9 MB (40 files, ~48 KB avg) | 188 KB |
| `det/shifts/` | 3.5 MB (only 19 of 40 games have shift data -- see `docs/DATA-SOURCES.md` 1.10.2's publication lag) | 920 KB |
| `peers/` (league-wide, rewritten whole each full pass) | 492 KB | 144 KB |
| `players/` (31 tracked skaters+goalies) | 1.5 MB | 632 KB (21 players) |
| `bio/` + `career/` | 124 KB + 124 KB | 16 KB + none yet (no PWHL career baseline -- see `CLAUDE.md` Open items) |
| `det/team_summary.json` + `det/team_record.json` | 36 KB | 40 KB |

**Growth estimate through one full season of each league,** scaling the
per-game directories (`games/`/`shots/`/`shifts/`) linearly by games
remaining and treating the roster-sized directories (`peers/`/
`players/`/`bio/`/`career/`/the two team-level JSON files) as
already near their steady-state size (they don't grow with games
played, only with roster turnover):

- **NHL, 82 games:** ~12.0 MB (games+shots+shifts, scaled from the
  current 40-game numbers) + ~2.3 MB (everything else) ≈ **~14.3 MB**.
- **PWHL, 30 games:** ~7.0 MB (games+shots+shifts, scaled from the
  current 5-game numbers) + ~0.8 MB (everything else) ≈ **~8 MB**.
- **Combined, one full season of both leagues: ~22 MB.** Because of the
  always-replaced single commit above, this number *is* the companion
  repo's steady-state size -- it does not keep growing season over
  season the way an accumulating-history scheme would. The one thing
  that genuinely accumulates slowly across *multiple* seasons is
  `career/<season>/` (a new, small directory per season a baseline was
  built "as of" -- ~124 KB/league/season at current roster sizes,
  old ones are never auto-deleted); at that rate even a decade of
  seasons adds only a couple of MB. Not worth building retention
  tooling for before it's a real problem.

This is comfortably within GitHub's own private-repo size norms (its
documented *soft* recommendation is to keep a repo under ~1 GB, with
warnings appearing well past that) -- there is no realistic path to that
size from this pipeline's own output.

**Transport:** `state-restore.sh`/`state-save.sh` take the remote URL
from `WINGDEX_STATE_REMOTE` (an `ssh://`/`git@host:...` URL for the real
private repo, or a `file:///...` path for offline testing -- see
`scripts/tests/test_state.sh`, which exercises both scripts' full
clone/push logic against a real local bare repo, zero network). An SSH
remote additionally requires `WINGDEX_STATE_SSH_KEY_PATH` (a deploy key
file) **and** `WINGDEX_STATE_KNOWN_HOSTS` (a pinned `known_hosts` file) --
the scripts fail closed (exit 2) if a key is given without pinned host
keys, rather than silently falling back to `ssh-keyscan`-style
trust-on-first-use. See `docs/PAGES-LAUNCH.md` for exactly how the
workflow populates both of those at runtime.

**One-time setup:** `scripts/state-init.sh <remote-url>` -- run once, by
hand, from a machine that already has a populated local `data/` (from a
real `--source live` run). It prints exactly what it's about to push
(which leagues, real sizes, file counts) and asks for confirmation before
doing anything. After that, the nightly job only ever calls
`state-restore.sh` (start of run) and `state-save.sh` (end of a
successful or partial run -- `state-save.sh` itself refuses, as a
deliberate no-op, to save a run whose own `data/last-refresh.json` says
`outcome: "failed"`, so a bad run's broken output is never persisted even
if the workflow's own gating had a bug).

## Testing it yourself

```sh
bash scripts/tests/test_refresh.sh
bash scripts/tests/test_install_launchd.sh
bash scripts/tests/test_state.sh
```

`test_refresh.sh` is fully offline: a stubbed `uv`/`node`/`npm`/`osascript`
(`scripts/tests/stubs/`) stands in for the one call that would otherwise be
a real NHL/PWHL API fetch and the one that would otherwise be a real Astro
build; every other call the script makes (config validation, the
min-interval check, the status-JSON builder, the User-Agent-contact check)
runs for real against the actual `pipeline/` directory, since those are
pure, offline Python with zero live calls of their own. See that file's own
header comment for the exact mechanism.

`test_install_launchd.sh` is narrower, deliberately: it never runs
`install-launchd.sh` end to end, since that would mean either touching the
real `~/Library/LaunchAgents` or running `launchctl` for real, both out of
scope for an automated test. It runs the real script only far enough to
confirm the contact-placeholder refusal fires (safe, since that check runs
-- and, as of this writing, correctly exits 1 on -- the real committed
`config/contact.json`, before the script ever reaches its y/N prompt or
touches the filesystem), plus pure unit tests of the
`build_start_calendar_interval_xml` function extracted directly from the
live file.

`test_state.sh` is fully offline too, against a REAL local bare git
repository reached over a `file://` remote (no network, no SSH, no
GitHub) -- `WINGDEX_STATE_SSH_KEY_PATH`/`WINGDEX_STATE_KNOWN_HOSTS` are
simply unset for this transport, exactly as they would be for any other
`file://` use, so the save/restore/init scripts' own clone/push logic
runs for real, unstubbed. Covers: the save/restore round trip, that
restore never touches `data/schema/` or the two republished top-level
JSON files, that restore replaces a league's tree wholesale (a stale
local-only file not in the remote snapshot is gone after restoring),
restoring from a brand-new empty remote is a clean no-op, `save` skips
(exit 0) on `outcome: "failed"` unless overridden, `save` proceeds on
`"ok"`/`"partial"`/a missing status file, and that two successive saves
leave the remote with exactly one commit (the no-history-growth design).

`shellcheck scripts/refresh.sh scripts/*.sh` if you have `shellcheck`
installed locally (not a dependency of this repo, and wasn't available in
the environment this was written in -- reviewed by hand for the usual
pitfalls instead: every variable expansion is quoted, no GNU-only flags, no
bash-4-only syntax like associative arrays or `${var^^}`, since stock macOS
ships bash 3.2 as `/bin/bash`).
