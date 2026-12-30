# Operations: the nightly/manual refresh

`scripts/refresh.sh` is the one script that updates everything: it fetches
new finished games for both leagues, recomputes derived data, rebuilds the
static site into a staging directory, smoke-checks it, and atomically swaps
it into `site/dist/` -- only on success. The owner runs it by hand to force
an update; a scheduler (launchd on macOS today, cron/systemd on Linux, a
future GitHub Actions job in Phase 4/5) runs the exact same script every
night. See `CLAUDE.md`'s "Open items" for what's still ahead (the actual
Pages deploy).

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
5. For each requested league (both, by default): runs `wingdex-pipeline run
   --league <league> --source live --team <team> --max-calls <cap>`, which
   covers ingestion, the offline recompute (per-player metrics, team
   summary), completeness invariants, and schema validation -- all in one
   step, since that's what `run` already does end to end (see
   `pipeline/wingdex_pipeline/cli.py`). A failure in one league is recorded
   and the other league still runs; the overall run is only marked
   partial/failed at the end, never aborted early over one league.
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
| 1 | One or more requested leagues failed, or the build/smoke-check/swap step failed. `data/last-refresh.json`'s `outcome` says `"partial"` (some of what was requested succeeded) or `"failed"` (none of it did). |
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
  "leagues": {
    "nhl": {
      "ran": true,
      "outcome": "ok",
      "calls_used": 31,
      "max_calls": 60,
      "games_ingested": 1,
      "games_unavailable": 0,
      "fail_step": null
    },
    "pwhl": {
      "ran": true,
      "outcome": "ok",
      "calls_used": 9,
      "max_calls": 20,
      "games_ingested": 0,
      "games_unavailable": 0,
      "fail_step": null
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
run. `fail_step` is a short machine string (currently just
`"pipeline_run"` or `"build_or_smoke_check"`) naming which step failed,
`null` when that component succeeded or didn't run.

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

**NHL**, per `wingdex-pipeline run --league nhl --source live`:

| Call | Count | Source |
|---|---|---|
| Schedule (`club-schedule-season`) | 1 | fixed, every run |
| League-wide peer refresh (`skater/summary` + `skater/realtime`, paginated at 100 rows/call + `goalie/summary`) | 19 (9 + 9 + 1) | fixed, every run -- `docs/DATA-SOURCES.md` 1.5 |
| Bio fetch (one roster call + up to `NHL_MAX_LANDING_CALLS_PER_RUN`=7 per-player landing fallbacks) | up to 8 | fixed, every run while any tracked player's bio is still missing -- `metrics/bio.py` |
| Per NEW finished game: boxscore + play-by-play (shots) + shift chart | 3/game | `docs/DATA-SOURCES.md` 1.2/1.4/1.10.1 |
| Career-baseline fetch (new skater: summary+realtime; new goalie: summary) | 2 or 1 per new/rebuilt player | normally ~0/night (immutable within a season -- see `metrics/career.py`); spikes at season rollover or a `schema_version` bump. **Run `uv run wingdex-pipeline migrate-career-baselines` before a schema bump to avoid this spike eating into the night's call cap** (see `docs/CLI.md`). |

`normal_max_calls: 60` covers the ~28 fixed overhead, several new games,
HTTP retry/backoff headroom (`http.py`'s `RateLimitedSession` counts a
retried attempt as a call), and a couple of incidental new-player career
fetches. `catchup_max_calls: 150` covers the same overhead plus roughly a
10-missed-game backlog (30 calls) and a fuller career-fetch catch-up.

**PWHL**, per `wingdex-pipeline run --league pwhl --source live`:

| Call | Count | Source |
|---|---|---|
| Season list + team resolution + schedule | 3 | fixed, every run -- `docs/DATA-SOURCES.md` 2.1-2.3 |
| League-wide peer refresh (skaters + goalies, `limit=500`, one call each -- no pagination cap, unlike NHL) | 2 | fixed, every run -- `docs/DATA-SOURCES.md` 2.6/2.7 |
| Bio fetch (up to `PWHL_MAX_PROFILE_CALLS_PER_RUN`=3 per-player profile calls -- no roster-level bulk endpoint exists) | up to 3 | fixed, every run while any tracked player's bio is still missing -- `metrics/bio.py` |
| Per NEW finished game: `gamesummary` + `gameshifts` + shot events | 3/game | `docs/DATA-SOURCES.md` 2.4/2.11.1/2.13 |

No PWHL career baseline exists yet (`capabilities.career` is `false`), so
there's no equivalent rollover/schema-bump spike to budget for. `
normal_max_calls: 20` covers the ~8 fixed overhead, several new games, and
retry headroom. `catchup_max_calls: 40` covers roughly an 8-missed-game
backlog (24 calls) on top of that.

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

**What launchd does and does not guarantee:** a `StartCalendarInterval` job
(04:30 local time here) that was missed because the Mac was asleep **does**
run once the Mac wakes up -- launchd remembers it was missed. launchd does
**not** wake a sleeping Mac just to run a job on time. If the Mac is
reliably asleep every night at 04:30, the refresh will run shortly after
it's next awake instead (still gated by the normal min-hours check, so this
is self-limiting, not a pile-up risk).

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

### A future GitHub Actions job (Phase 4/5)

Nothing in `scripts/refresh.sh` assumes macOS or a TTY, specifically so a
GitHub Actions workflow can call it directly later (checking out the repo,
installing `uv`/Node, then `./scripts/refresh.sh`) instead of needing a
parallel implementation. Not built in this round -- see `CLAUDE.md`'s
"Open items" and `docs/ROADMAP.md` for the full Phase 4 plan (the `data`
branch publish, Pages deploy).

## Testing it yourself

```sh
bash scripts/tests/test_refresh.sh
```

Fully offline: a stubbed `uv`/`node`/`npm`/`osascript`
(`scripts/tests/stubs/`) stands in for the one call that would otherwise be
a real NHL/PWHL API fetch and the one that would otherwise be a real Astro
build; every other call the script makes (config validation, the
min-interval check, the status-JSON builder) runs for real against the
actual `pipeline/` directory, since those are pure, offline Python with
zero live calls of their own. See that file's own header comment for the
exact mechanism.

`shellcheck scripts/refresh.sh scripts/*.sh` if you have `shellcheck`
installed locally (not a dependency of this repo, and wasn't available in
the environment this was written in -- reviewed by hand for the usual
pitfalls instead: every variable expansion is quoted, no GNU-only flags, no
bash-4-only syntax like associative arrays or `${var^^}`, since stock macOS
ships bash 3.2 as `/bin/bash`).
