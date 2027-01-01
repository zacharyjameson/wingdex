#!/usr/bin/env bash
# wingdex nightly/manual refresh: fetch new games for both leagues, recompute
# derived data, rebuild the static site into a staging directory, smoke-check
# it, and atomically swap it into site/dist/ on success. Safe to run by hand
# (to force an update) and from a scheduler (scripts/launchd/, cron, a future
# GitHub Actions job) -- see docs/OPERATIONS.md for the full operator guide.
#
# Exit codes (see docs/OPERATIONS.md "Exit codes" for the authoritative list):
#   0  success, OR a clean no-op (lock held elsewhere / min-interval not
#      elapsed / --dry-run / --rollback succeeded) -- never treated as a
#      failure by a scheduler
#   1  one or more requested leagues failed, or the build/smoke-check/swap
#      step failed (data/last-refresh.json's "outcome" says partial/failed)
#   3  refused: running as root
#   4  refused: a required tool (uv, node, npm) is not on PATH
#   5  refused: config/refresh.json is missing or fails schema validation
#   7  --rollback requested but there is no previous build to roll back to
#  64  command-line usage error (unknown flag, missing value, unknown league)
#
# Nothing in this script assumes macOS or a TTY (a future GitHub Actions job
# can call it directly, see docs/OPERATIONS.md).

set -euo pipefail

# ---------------------------------------------------------------------------
# Exit code constants
# ---------------------------------------------------------------------------
readonly EXIT_OK=0
readonly EXIT_RUN_FAILED=1
readonly EXIT_ROOT=3
readonly EXIT_TOOL_MISSING=4
readonly EXIT_BAD_CONFIG=5
readonly EXIT_ROLLBACK_UNAVAILABLE=7
readonly EXIT_USAGE=64

# ---------------------------------------------------------------------------
# Resolve repo root from the script's own location -- works from any cwd and
# under launchd/cron, which invoke this script with a minimal environment
# and an unrelated (or absent) working directory.
# ---------------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PIPELINE_DIR="${REPO_ROOT}/pipeline"
SITE_DIR="${REPO_ROOT}/site"
DATA_DIR="${REPO_ROOT}/data"
LOG_DIR="${REPO_ROOT}/logs"
LOCK_DIR="${REPO_ROOT}/.refresh.lock"
CONFIG_FILE="${REPO_ROOT}/config/refresh.json"
STATUS_FILE="${DATA_DIR}/last-refresh.json"
LAST_FAILURE_FILE="${LOG_DIR}/LAST-FAILURE.txt"
BUILD_STATUS_SCRIPT="${SCRIPT_DIR}/build_status_json.py"

DIST_DIR="${SITE_DIR}/dist"
DIST_PREV_DIR="${SITE_DIR}/dist.prev"
DIST_PREV_INCOMING_DIR="${SITE_DIR}/dist.prev.incoming"
STAGING_DIR="${SITE_DIR}/dist.staging"

# ---------------------------------------------------------------------------
# Flags / defaults
# ---------------------------------------------------------------------------
LEAGUE_ARG=""
FORCE=0
CATCH_UP=0
DRY_RUN=0
NO_BUILD=0
ROLLBACK=0
CANARY=0

usage() {
  cat <<'EOF'
usage: scripts/refresh.sh [options]

Options:
  --league nhl|pwhl   Only refresh one league (default: both, per config/refresh.json)
  --force             Bypass the minimum-hours-between-refreshes check
  --catch-up          Use each league's larger catch-up call cap (a multi-day gap)
  --dry-run           Make zero live calls; print the plan and exit (no build, no swap)
  --no-build          Refresh data only; skip the site build/smoke-check/swap
  --rollback          Swap site/dist/ and site/dist.prev/ back, then exit
  --canary            Reachability probe: at most ONE live call per requested league
                      (the cheapest documented schedule/scorebar fetch), reports the
                      raw HTTP status + exact User-Agent sent. Writes only the status
                      file (data/last-refresh.json) -- no games/peers/players touched,
                      no build, no swap. Ignores --force/--catch-up/--dry-run/--no-build
                      and the min-hours-between-refreshes gate (a canary is a deliberate,
                      explicit probe -- it should never be silently skipped).
  --help              Show this message

See docs/OPERATIONS.md for the full guide (status file, logs, exit codes,
call-budget derivation, launchd/cron/systemd setup).
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --league)
      [ $# -ge 2 ] || { echo "ERROR: --league requires a value" >&2; usage >&2; exit "${EXIT_USAGE}"; }
      LEAGUE_ARG="$2"
      shift 2
      ;;
    --force) FORCE=1; shift ;;
    --catch-up) CATCH_UP=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    --no-build) NO_BUILD=1; shift ;;
    --rollback) ROLLBACK=1; shift ;;
    --canary) CANARY=1; shift ;;
    --help|-h) usage; exit "${EXIT_OK}" ;;
    *)
      echo "ERROR: unknown argument: $1" >&2
      usage >&2
      exit "${EXIT_USAGE}"
      ;;
  esac
done

# ---------------------------------------------------------------------------
# Logging: always tee to both the dated logfile and stdout (see
# docs/OPERATIONS.md -- this is a deliberate simplification of "tee when
# interactive": always teeing is harmless under launchd/cron too, and keeps
# this script's own tests able to assert on stdout directly).
# ---------------------------------------------------------------------------
mkdir -p "${LOG_DIR}"
LOG_FILE="${LOG_DIR}/refresh-$(date -u +%Y%m%d).log"
exec > >(tee -a "${LOG_FILE}") 2>&1

log() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
log_err() { printf '%s ERROR: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }

iso_now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# ---------------------------------------------------------------------------
# Refuse to run as root. WINGDEX_REFRESH_FAKE_UID lets the offline test
# suite exercise this path without actually needing a root shell.
# ---------------------------------------------------------------------------
check_not_root() {
  local uid
  uid="${WINGDEX_REFRESH_FAKE_UID:-$(id -u)}"
  if [ "${uid}" -eq 0 ]; then
    log_err "Refusing to run as root (uid=${uid})."
    exit "${EXIT_ROOT}"
  fi
}

# ---------------------------------------------------------------------------
# PATH: launchd/cron hand this script a minimal environment, so PATH often
# doesn't include where uv/node actually live. Add the usual locations for
# both Apple Silicon and Intel Homebrew, a user-local install, cargo (uv can
# be installed via cargo), and an nvm default install -- then fail closed
# with a clear message if uv/node/npm still can't be found.
# ---------------------------------------------------------------------------
setup_path() {
  local candidates="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/local/sbin"
  candidates="${candidates}:${HOME}/.local/bin:${HOME}/.cargo/bin"

  local nvm_dir="${NVM_DIR:-${HOME}/.nvm}"
  if [ -f "${nvm_dir}/alias/default" ]; then
    local nvm_version
    nvm_version="$(cat "${nvm_dir}/alias/default" 2>/dev/null || true)"
    if [ -n "${nvm_version}" ] && [ -d "${nvm_dir}/versions/node/${nvm_version}/bin" ]; then
      candidates="${candidates}:${nvm_dir}/versions/node/${nvm_version}/bin"
    fi
  fi
  if [ -d "${nvm_dir}/versions/node" ]; then
    local d
    for d in "${nvm_dir}"/versions/node/*/bin; do
      [ -d "${d}" ] && candidates="${candidates}:${d}"
    done
  fi

  # Append (never prepend) these candidates: whatever the caller's own
  # PATH already resolves wins, same as normal shell PATH semantics --
  # this also means a test's own stubbed uv/node/npm (prepended onto PATH
  # before invoking this script) is never shadowed by a real install
  # living in one of these well-known locations.
  export PATH="${PATH}:${candidates}:/usr/bin:/bin:/usr/sbin:/sbin"
}

require_tool() {
  local name="$1"
  # WINGDEX_REFRESH_FORCE_MISSING_TOOL lets the offline test suite exercise
  # this fail-closed path for real, without needing to actually uninstall
  # uv/node/npm from the machine running the tests -- same spirit as
  # WINGDEX_REFRESH_FAKE_UID for the root check above.
  if [ "${name}" = "${WINGDEX_REFRESH_FORCE_MISSING_TOOL:-}" ] || ! command -v "${name}" >/dev/null 2>&1; then
    log_err "Required tool '${name}' not found on PATH."
    log_err "PATH searched: ${PATH}"
    log_err "Install it, or add its directory to PATH, then re-run."
    exit "${EXIT_TOOL_MISSING}"
  fi
}

# ---------------------------------------------------------------------------
# Self-heal: if a previous run was killed between the two renames in
# atomic_swap (see below), dist/ could be momentarily missing with its
# would-be-replacement sitting in dist.prev.incoming/. Recover it before
# doing anything else, rather than leaving the live site missing.
# ---------------------------------------------------------------------------
self_heal_dist() {
  if [ ! -d "${DIST_DIR}" ] && [ -d "${DIST_PREV_INCOMING_DIR}" ]; then
    log "Recovering from an interrupted swap: restoring dist/ from dist.prev.incoming/."
    mv "${DIST_PREV_INCOMING_DIR}" "${DIST_DIR}"
  fi
}

# ---------------------------------------------------------------------------
# Single-instance lock (mkdir is atomic across both macOS and Linux
# filesystems). Stale-lock detection: if the pid recorded in the lock isn't
# actually running, the lock is from a crashed/killed prior run and is
# removed automatically.
# ---------------------------------------------------------------------------
LOCK_HELD=0

acquire_lock() {
  local attempts=0
  while ! mkdir "${LOCK_DIR}" 2>/dev/null; do
    local lock_pid=""
    if [ -f "${LOCK_DIR}/pid" ]; then
      lock_pid="$(cat "${LOCK_DIR}/pid" 2>/dev/null || true)"
    fi
    if [ -n "${lock_pid}" ] && kill -0 "${lock_pid}" 2>/dev/null; then
      log "Another refresh is already running (pid=${lock_pid}). Exiting cleanly."
      exit "${EXIT_OK}"
    fi
    log "Found a stale lock (recorded pid=${lock_pid:-unknown}, not running) -- removing it."
    rm -rf "${LOCK_DIR}"
    attempts=$((attempts + 1))
    if [ "${attempts}" -ge 5 ]; then
      log_err "Could not acquire the lock after ${attempts} attempts."
      exit "${EXIT_RUN_FAILED}"
    fi
  done
  echo "$$" > "${LOCK_DIR}/pid"
  LOCK_HELD=1
  trap release_lock EXIT
}

release_lock() {
  if [ "${LOCK_HELD}" -eq 1 ]; then
    rm -rf "${LOCK_DIR}"
    LOCK_HELD=0
  fi
}

# ---------------------------------------------------------------------------
# config/refresh.json: validated by pipeline/wingdex_pipeline/refresh_config.py
# (same jsonschema machinery every other pipeline-written document uses) --
# an invalid config fails this whole run closed before any live call, build,
# or lock-protected work happens.
# ---------------------------------------------------------------------------
load_config() {
  local tmp_out tmp_err
  tmp_out="$(mktemp "${TMPDIR:-/tmp}/wingdex-refresh-config.XXXXXX")"
  tmp_err="$(mktemp "${TMPDIR:-/tmp}/wingdex-refresh-config-err.XXXXXX")"
  if ! uv run --project "${PIPELINE_DIR}" python -m wingdex_pipeline.refresh_config \
      "${CONFIG_FILE}" --shell > "${tmp_out}" 2> "${tmp_err}"; then
    log_err "Invalid or unreadable ${CONFIG_FILE}:"
    while IFS= read -r line; do log_err "  ${line}"; done < "${tmp_err}"
    rm -f "${tmp_out}" "${tmp_err}"
    exit "${EXIT_BAD_CONFIG}"
  fi
  # shellcheck disable=SC1090
  . "${tmp_out}"
  rm -f "${tmp_out}" "${tmp_err}"
}

# ---------------------------------------------------------------------------
# User-Agent-contact task (2026-12-30): config/contact.json's
# user_agent_contact_url is still a placeholder (confirmed as of this
# writing) -- warn loudly here on every real (non-dry-run) run, every
# time, rather than blocking it (http.py's own independent check, fired
# from RateLimitedSession's constructor, is the second layer of this --
# see that module). Never fails the run; this is advisory only.
# ---------------------------------------------------------------------------
warn_if_placeholder_contact() {
  local check_out rc=0
  check_out="$(uv run --project "${PIPELINE_DIR}" python -m wingdex_pipeline.contact_config --check 2>&1)" \
    || rc=$?
  if [ "${rc}" -eq 1 ] && [ "${check_out}" = "placeholder" ]; then
    log "WARNING: config/contact.json's user_agent_contact_url is still the placeholder -- " \
      "the honest User-Agent this run sends to the NHL/PWHL APIs has no real way for anyone " \
      "there to reach the operator. Replace it with a real, resolving URL (no personal name " \
      "or email) before relying on this at any real live-call volume. See that file's own " \
      "\$comment."
  elif [ "${rc}" -ne 0 ] && [ "${check_out}" != "real" ]; then
    # Covers a missing/invalid config/contact.json -- same "warn, never
    # block" posture as the placeholder case itself.
    log "WARNING: could not determine User-Agent contact status (${check_out}) -- see " \
      "config/contact.json."
  fi
}

league_team() {
  case "$1" in
    nhl) printf '%s' "${REFRESH_NHL_TEAM}" ;;
    pwhl) printf '%s' "${REFRESH_PWHL_TEAM}" ;;
  esac
}

league_cap() {
  if [ "${CATCH_UP}" -eq 1 ]; then
    case "$1" in
      nhl) printf '%s' "${REFRESH_NHL_CATCHUP_MAX_CALLS}" ;;
      pwhl) printf '%s' "${REFRESH_PWHL_CATCHUP_MAX_CALLS}" ;;
    esac
  else
    case "$1" in
      nhl) printf '%s' "${REFRESH_NHL_NORMAL_MAX_CALLS}" ;;
      pwhl) printf '%s' "${REFRESH_PWHL_NORMAL_MAX_CALLS}" ;;
    esac
  fi
}

resolve_requested_leagues() {
  if [ -z "${LEAGUE_ARG}" ]; then
    printf '%s' "${REFRESH_LEAGUES}"
    return
  fi
  case " ${REFRESH_LEAGUES} " in
    *" ${LEAGUE_ARG} "*) printf '%s' "${LEAGUE_ARG}" ;;
    *)
      log_err "Unknown league '${LEAGUE_ARG}' (known: ${REFRESH_LEAGUES})"
      exit "${EXIT_USAGE}"
      ;;
  esac
}

# ---------------------------------------------------------------------------
# Minimum hours between live refreshes. Decided entirely in Python for
# robust ISO-8601 parsing (BSD vs. GNU `date` disagree on parsing syntax;
# this sidesteps that rather than juggling two codepaths). Fails OPEN (prints
# 0 / "proceed") on any unreadable/corrupt status file -- a bad status file
# must never permanently wedge the refresh into skipping forever.
# ---------------------------------------------------------------------------
should_skip_for_min_interval() {
  if [ "${FORCE}" -eq 1 ]; then
    printf '0'
    return
  fi
  uv run --project "${PIPELINE_DIR}" python - "${STATUS_FILE}" "${REFRESH_MIN_HOURS}" <<'PY'
import json, sys
from datetime import datetime, timezone

status_path, min_hours = sys.argv[1], float(sys.argv[2])
try:
    with open(status_path) as f:
        doc = json.load(f)
    start = doc.get("start")
    if not start:
        print(0)
    else:
        last = datetime.fromisoformat(start.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        elapsed_hours = (now - last).total_seconds() / 3600.0
        print(1 if elapsed_hours < min_hours else 0)
except FileNotFoundError:
    print(0)
except Exception:
    print(0)
PY
}

# ---------------------------------------------------------------------------
# Run one league's pipeline refresh. Sets RESULT_* globals. Never raises --
# a league's own failure is recorded, not propagated, so the caller can move
# on to the other league (see main()).
# ---------------------------------------------------------------------------
RESULT_OUTCOME=""
RESULT_CALLS_USED=""
RESULT_MAX_CALLS=""
RESULT_GAMES_INGESTED=""
RESULT_GAMES_UNAVAILABLE=""
RESULT_FAIL_STEP=""
RESULT_APPEARANCE_UNKNOWN_TOI=""

json_field() {
  # $1 = json file, $2 = top-level field name. Prints "" for null/missing.
  # A list value (games_shifts_unavailable) prints its LENGTH, not itself.
  uv run --project "${PIPELINE_DIR}" python - "$1" "$2" <<'PY'
import json, sys
path, field = sys.argv[1], sys.argv[2]
with open(path) as f:
    doc = json.load(f)
value = doc.get(field)
if isinstance(value, list):
    print(len(value))
elif value is None:
    print("")
else:
    print(value)
PY
}

canary_json_field() {
  # $1 = the one-line JSON text `wingdex-pipeline network-canary` printed
  # to stdout, $2 = field name. Prints "true"/"false" for a JSON bool,
  # "" for null/missing, the raw value otherwise -- deliberately NOT
  # json_field() above, which reads from a FILE path; this reads from a
  # string already captured in a shell variable. Uses `python -c` (the
  # script as an ARGUMENT), not `python -` with a heredoc -- `python -`
  # reads the program itself from stdin, which would consume the very
  # pipe this function also needs stdin for to deliver the JSON text,
  # leaving sys.stdin empty by the time the program tried to read it
  # (a real bug, caught by this function's own offline tests).
  printf '%s' "$1" | uv run --project "${PIPELINE_DIR}" python -c '
import json, sys
doc = json.loads(sys.stdin.read())
value = doc.get(sys.argv[1])
if isinstance(value, bool):
    print("true" if value else "false")
elif value is None:
    print("")
else:
    print(value)
' "$2"
}

run_canary_mode() {
  check_not_root
  require_tool uv
  acquire_lock
  load_config
  warn_if_placeholder_contact

  REQUESTED_LEAGUES="$(resolve_requested_leagues)"
  START_ISO="$(iso_now)"

  CANARY_NHL_OK=""; CANARY_NHL_HTTP_STATUS=""; CANARY_NHL_ERROR=""
  CANARY_PWHL_OK=""; CANARY_PWHL_HTTP_STATUS=""; CANARY_PWHL_ERROR=""
  local league team out rc ok http_status err ua all_ok=1

  for league in ${REQUESTED_LEAGUES}; do
    team="$(league_team "${league}")"
    log "[${league}] canary: uv run wingdex-pipeline network-canary --league ${league} --team ${team} (at most one live call)"
    rc=0
    out="$(uv run --project "${PIPELINE_DIR}" wingdex-pipeline network-canary --league "${league}" --team "${team}")" || rc=$?
    ok="$(canary_json_field "${out}" ok)"
    http_status="$(canary_json_field "${out}" http_status)"
    err="$(canary_json_field "${out}" error)"
    ua="$(canary_json_field "${out}" user_agent)"
    log "[${league}] canary result: ok=${ok} http_status=${http_status:-none} user_agent=${ua}"
    if [ -n "${err}" ]; then
      log "[${league}] canary error detail: ${err}"
    fi
    case "${league}" in
      nhl) CANARY_NHL_OK="${ok}"; CANARY_NHL_HTTP_STATUS="${http_status}"; CANARY_NHL_ERROR="${err}" ;;
      pwhl) CANARY_PWHL_OK="${ok}"; CANARY_PWHL_HTTP_STATUS="${http_status}"; CANARY_PWHL_ERROR="${err}" ;;
    esac
    [ "${ok}" = "true" ] || all_ok=0
    [ "${rc}" -eq 0 ] || all_ok=0
  done

  OVERALL_OUTCOME="ok"
  [ "${all_ok}" -eq 1 ] || OVERALL_OUTCOME="failed"

  write_canary_status_file

  if [ "${all_ok}" -eq 1 ]; then
    log "Canary finished: every requested league's feed answered normally from here."
    exit "${EXIT_OK}"
  fi
  log_err "Canary finished: at least one league's feed did not answer normally from here -- see above, and data/last-refresh.json."
  exit "${EXIT_RUN_FAILED}"
}

write_canary_status_file() {
  mkdir -p "${DATA_DIR}"
  export REFRESH_START="${START_ISO}"
  export REFRESH_END="$(iso_now)"
  export REFRESH_OUTCOME="${OVERALL_OUTCOME}"
  export REFRESH_DRY_RUN_FLAG=0
  export REFRESH_CATCH_UP_FLAG=0
  export REFRESH_CANARY_FLAG=1
  export REFRESH_CANARY_NHL_OK="${CANARY_NHL_OK}" REFRESH_CANARY_NHL_HTTP_STATUS="${CANARY_NHL_HTTP_STATUS}"
  export REFRESH_CANARY_NHL_ERROR="${CANARY_NHL_ERROR}"
  export REFRESH_CANARY_PWHL_OK="${CANARY_PWHL_OK}" REFRESH_CANARY_PWHL_HTTP_STATUS="${CANARY_PWHL_HTTP_STATUS}"
  export REFRESH_CANARY_PWHL_ERROR="${CANARY_PWHL_ERROR}"
  # Leagues/build/swap all stay "didn't run" -- a canary never touches
  # games/peers/players and never builds/swaps the site, by design.
  export REFRESH_NHL_RAN=0 REFRESH_NHL_OUTCOME="" REFRESH_NHL_CALLS_USED="" REFRESH_NHL_MAX_CALLS=""
  export REFRESH_NHL_GAMES_INGESTED="" REFRESH_NHL_GAMES_UNAVAILABLE="" REFRESH_NHL_FAIL_STEP=""
  export REFRESH_NHL_GATE="" REFRESH_NHL_RECONCILIATION="" REFRESH_NHL_SHIFTS_DEFERRED=""
  export REFRESH_NHL_SHIFTS_GIVEN_UP="" REFRESH_NHL_APPEARANCE_UNKNOWN_TOI=""
  export REFRESH_PWHL_RAN=0 REFRESH_PWHL_OUTCOME="" REFRESH_PWHL_CALLS_USED="" REFRESH_PWHL_MAX_CALLS=""
  export REFRESH_PWHL_GAMES_INGESTED="" REFRESH_PWHL_GAMES_UNAVAILABLE="" REFRESH_PWHL_FAIL_STEP=""
  export REFRESH_PWHL_GATE="" REFRESH_PWHL_RECONCILIATION="" REFRESH_PWHL_SHIFTS_DEFERRED=""
  export REFRESH_PWHL_SHIFTS_GIVEN_UP="" REFRESH_PWHL_APPEARANCE_UNKNOWN_TOI=""
  export REFRESH_BUILD_RAN=0 REFRESH_BUILD_OUTCOME="skipped" REFRESH_BUILD_FAIL_STEP=""
  export REFRESH_SWAP_OUTCOME="skipped"

  uv run --project "${PIPELINE_DIR}" python "${BUILD_STATUS_SCRIPT}" > "${STATUS_FILE}"
}

set_shift_retry_args() {
  # NHL-only bounded shift-data retry (game-gated-refresh task,
  # 2026-12-30, config/refresh.json's leagues.nhl.shift_retry) --
  # fills the SHIFT_RETRY_ARGS array (empty for a league with no such
  # block: PWHL, or an older config that predates this field). A real
  # bash array, not word-split command substitution, so a value is
  # never accidentally re-split or glob-expanded.
  SHIFT_RETRY_ARGS=()
  case "$1" in
    nhl)
      if [ -n "${REFRESH_NHL_SHIFT_RETRY_MAX_GAMES:-}" ]; then
        SHIFT_RETRY_ARGS=(
          --shift-retry-max-games "${REFRESH_NHL_SHIFT_RETRY_MAX_GAMES}"
          --shift-retry-max-age-days "${REFRESH_NHL_SHIFT_RETRY_MAX_AGE_DAYS}"
        )
      fi
      ;;
  esac
}

set_max_days_since_full_refresh_args() {
  # Gate-semantics task (2026-12-30), both leagues (unlike
  # SHIFT_RETRY_ARGS, which is NHL-only -- see config/refresh.json's
  # own top-level max_days_since_full_refresh). Empty when the config
  # predates this field.
  MAX_DAYS_SINCE_FULL_REFRESH_ARGS=()
  if [ -n "${REFRESH_MAX_DAYS_SINCE_FULL_REFRESH:-}" ]; then
    MAX_DAYS_SINCE_FULL_REFRESH_ARGS=(
      --max-days-since-full-refresh "${REFRESH_MAX_DAYS_SINCE_FULL_REFRESH}"
    )
  fi
}

run_one_league() {
  local league="$1" team cap json_summary call_count_file rc
  team="$(league_team "${league}")"
  cap="$(league_cap "${league}")"
  json_summary="$(mktemp "${TMPDIR:-/tmp}/wingdex-${league}-summary.XXXXXX")"
  rm -f "${json_summary}"
  call_count_file="$(mktemp "${TMPDIR:-/tmp}/wingdex-${league}-callcount.XXXXXX")"
  rm -f "${call_count_file}"

  RESULT_MAX_CALLS="${cap}"
  RESULT_CALLS_USED=""
  RESULT_GAMES_INGESTED=""
  RESULT_GAMES_UNAVAILABLE=""
  RESULT_FAIL_STEP=""
  RESULT_GATE=""
  RESULT_RECONCILIATION=""
  RESULT_SHIFTS_DEFERRED=""
  RESULT_SHIFTS_GIVEN_UP=""
  RESULT_APPEARANCE_UNKNOWN_TOI=""

  set_shift_retry_args "${league}"
  set_max_days_since_full_refresh_args
  log "[${league}] uv run wingdex-pipeline run --league ${league} --source live --team ${team} --max-calls ${cap}"
  rc=0
  # "${ARR[@]+"${ARR[@]}"}" rather than a bare "${ARR[@]}": bash 3.2
  # (stock /bin/bash on macOS, confirmed by direct testing while
  # building this) raises "unbound variable" under `set -u` expanding
  # an EMPTY array with plain [@] -- this idiom is the bash-3.2-safe
  # way to splice "zero or more args" either way.
  uv run --project "${PIPELINE_DIR}" wingdex-pipeline run \
    --league "${league}" --source live --team "${team}" --max-calls "${cap}" \
    --json-summary "${json_summary}" --call-count-file "${call_count_file}" \
    "${SHIFT_RETRY_ARGS[@]+"${SHIFT_RETRY_ARGS[@]}"}" \
    "${MAX_DAYS_SINCE_FULL_REFRESH_ARGS[@]+"${MAX_DAYS_SINCE_FULL_REFRESH_ARGS[@]}"}" || rc=$?

  # Crash-accounting task (2026-12-30): call_count_file is written
  # DURABLY after every single live call (see http.py's
  # RateLimitedSession.call_count_path) -- unlike json_summary below
  # (only ever written at the end of a SUCCESSFUL run), this file holds
  # an accurate count even when the pipeline process crashed partway
  # through (e.g. a real CompletenessError), so "calls used" is never
  # blank for a failed run that had actually spent some of its budget.
  # Read unconditionally, regardless of rc.
  if [ -s "${call_count_file}" ]; then
    RESULT_CALLS_USED="$(cat "${call_count_file}")"
  fi
  rm -f "${call_count_file}"

  if [ "${rc}" -eq 0 ] && [ -s "${json_summary}" ]; then
    RESULT_GAMES_INGESTED="$(json_field "${json_summary}" games_ingested)"
    RESULT_GAMES_UNAVAILABLE="$(json_field "${json_summary}" games_shifts_unavailable)"
    RESULT_GATE="$(json_field "${json_summary}" gate)"
    RESULT_RECONCILIATION="$(json_field "${json_summary}" reconciliation)"
    RESULT_SHIFTS_DEFERRED="$(json_field "${json_summary}" games_shifts_deferred)"
    RESULT_SHIFTS_GIVEN_UP="$(json_field "${json_summary}" games_shifts_given_up)"
    RESULT_APPEARANCE_UNKNOWN_TOI="$(json_field "${json_summary}" appearance_unknown_toi)"
    if [ "${RESULT_RECONCILIATION}" = "persisted_mismatch" ]; then
      # Team-record-reconciliation task (2026-12-30): every document
      # this run wrote is still individually valid (the pipeline
      # itself returned 0, by design -- see cli.py's
      # _reconcile_team_record) but the team-record-vs-games-on-disk
      # mismatch survived one retry, so this league's run is "partial"
      # rather than "ok". The next run re-checks from scratch.
      RESULT_OUTCOME="partial"
      log "[${league}] partial: team-record completeness mismatch persisted after retry " \
        "(gate=${RESULT_GATE}) -- see the pipeline's own WARNING above. Will re-check next run."
    else
      RESULT_OUTCOME="ok"
      log "[${league}] ok (gate=${RESULT_GATE}): calls_used=${RESULT_CALLS_USED} games_ingested=${RESULT_GAMES_INGESTED}"
    fi
    if [ -n "${RESULT_APPEARANCE_UNKNOWN_TOI}" ] && [ "${RESULT_APPEARANCE_UNKNOWN_TOI}" != "0" ]; then
      # Adolfsson reconciliation-crash fix (2026-12-30): a player
      # counted as having appeared with unknown TOI (completeness.py's
      # module docstring item 2) -- never fails the run, but never
      # silent either. Full per-player detail is in the pipeline's own
      # stdout WARNING lines above, already captured by this script's
      # log file; this is just the count for the status file.
      log "[${league}] note: ${RESULT_APPEARANCE_UNKNOWN_TOI} appearance(s) counted with unknown TOI -- see WARNING(s) above."
    fi
  else
    RESULT_OUTCOME="failed"
    RESULT_FAIL_STEP="pipeline_run"
    log_err "[${league}] pipeline run failed (exit ${rc}); calls_used=${RESULT_CALLS_USED:-unknown} (from the durable call-count file, since --json-summary is never written on a crash)."
  fi
  rm -f "${json_summary}"
}

# ---------------------------------------------------------------------------
# Site build (staging), smoke check, atomic swap.
#
# Astro's `--outDir` moves built files with a filesystem rename internally
# (confirmed by direct testing while building this script): that FAILS with
# EXDEV ("cross-device link not permitted") if outDir is on a different
# filesystem/volume than the site directory -- e.g. plain /tmp on macOS.
# STAGING_DIR is therefore always a sibling of dist/ inside site/ itself,
# guaranteed to be on the same filesystem, which avoids the problem
# entirely rather than needing a "build in place and copy" fallback.
# ---------------------------------------------------------------------------
build_site() {
  log "Building site into staging (${STAGING_DIR})..."
  rm -rf "${STAGING_DIR}"
  ( cd "${SITE_DIR}" && npm run build -- --outDir "${STAGING_DIR}" )
}

smoke_check() {
  local dir="$1" ok=1 f
  local required_files="index.html clutch/index.html lines/index.html trending/index.html"
  for f in ${required_files}; do
    if [ ! -s "${dir}/${f}" ]; then
      log_err "smoke check: missing or empty ${f}"
      ok=0
    fi
  done
  if ! ls "${dir}"/players/*/index.html >/dev/null 2>&1; then
    log_err "smoke check: no NHL player page found under players/<id>/"
    ok=0
  fi
  if ! ls "${dir}"/clutch/players/*/index.html >/dev/null 2>&1; then
    log_err "smoke check: no PWHL player page found under clutch/players/<id>/"
    ok=0
  fi
  if [ -s "${dir}/index.html" ] && ! grep -q 'http-equiv="Content-Security-Policy"' "${dir}/index.html"; then
    log_err "smoke check: CSP meta tag missing from index.html"
    ok=0
  fi
  if grep -rIl 'style="' "${dir}" >/dev/null 2>&1; then
    log_err "smoke check: found inline style=\"...\" attribute(s) in built output"
    ok=0
  fi
  if grep -rIl '<script' "${dir}" >/dev/null 2>&1; then
    log_err "smoke check: found <script> tag(s) in built output"
    ok=0
  fi
  [ "${ok}" -eq 1 ]
}

atomic_swap() {
  if [ ! -d "${STAGING_DIR}" ]; then
    log_err "atomic_swap: staging directory missing -- refusing to swap."
    return 1
  fi
  rm -rf "${DIST_PREV_INCOMING_DIR}"
  if [ -d "${DIST_DIR}" ]; then
    mv "${DIST_DIR}" "${DIST_PREV_INCOMING_DIR}"
  fi
  mv "${STAGING_DIR}" "${DIST_DIR}"
  if [ -d "${DIST_PREV_INCOMING_DIR}" ]; then
    rm -rf "${DIST_PREV_DIR}"
    mv "${DIST_PREV_INCOMING_DIR}" "${DIST_PREV_DIR}"
  fi
  log "Swap complete: site/dist/ is the new build; site/dist.prev/ holds the previous one."
}

do_rollback() {
  if [ ! -d "${DIST_PREV_DIR}" ]; then
    log_err "No previous build at ${DIST_PREV_DIR} to roll back to."
    exit "${EXIT_ROLLBACK_UNAVAILABLE}"
  fi
  local tmp="${SITE_DIR}/dist.rollback.tmp"
  rm -rf "${tmp}"
  if [ -d "${DIST_DIR}" ]; then
    mv "${DIST_DIR}" "${tmp}"
  fi
  mv "${DIST_PREV_DIR}" "${DIST_DIR}"
  if [ -d "${tmp}" ]; then
    mv "${tmp}" "${DIST_PREV_DIR}"
  fi
  log "Rolled back: site/dist/ now serves the previous build (site/dist.prev/ holds what was live before this)."
}

rotate_logs() {
  local retention_days="$1"
  find "${LOG_DIR}" -maxdepth 1 -name 'refresh-*.log' -type f -mtime "+${retention_days}" -print -delete \
    2>/dev/null || true
}

notify_failure_macos() {
  local message="$1"
  if [ "$(uname)" = "Darwin" ] && command -v osascript >/dev/null 2>&1; then
    osascript -e "display notification \"${message}\" with title \"wingdex refresh.sh\"" >/dev/null 2>&1 || true
  fi
}

write_status_file() {
  mkdir -p "${DATA_DIR}"
  export REFRESH_START="${START_ISO}"
  export REFRESH_END="$(iso_now)"
  export REFRESH_OUTCOME="${OVERALL_OUTCOME}"
  export REFRESH_DRY_RUN_FLAG="${DRY_RUN}"
  export REFRESH_CATCH_UP_FLAG="${CATCH_UP}"

  export REFRESH_NHL_RAN="${NHL_RAN}" REFRESH_NHL_OUTCOME="${NHL_OUTCOME}"
  export REFRESH_NHL_CALLS_USED="${NHL_CALLS_USED}" REFRESH_NHL_MAX_CALLS="${NHL_MAX_CALLS}"
  export REFRESH_NHL_GAMES_INGESTED="${NHL_GAMES_INGESTED}"
  export REFRESH_NHL_GAMES_UNAVAILABLE="${NHL_GAMES_UNAVAILABLE}" REFRESH_NHL_FAIL_STEP="${NHL_FAIL_STEP}"
  export REFRESH_NHL_GATE="${NHL_GATE}" REFRESH_NHL_RECONCILIATION="${NHL_RECONCILIATION}"
  export REFRESH_NHL_SHIFTS_DEFERRED="${NHL_SHIFTS_DEFERRED}" REFRESH_NHL_SHIFTS_GIVEN_UP="${NHL_SHIFTS_GIVEN_UP}"
  export REFRESH_NHL_APPEARANCE_UNKNOWN_TOI="${NHL_APPEARANCE_UNKNOWN_TOI}"

  export REFRESH_PWHL_RAN="${PWHL_RAN}" REFRESH_PWHL_OUTCOME="${PWHL_OUTCOME}"
  export REFRESH_PWHL_CALLS_USED="${PWHL_CALLS_USED}" REFRESH_PWHL_MAX_CALLS="${PWHL_MAX_CALLS}"
  export REFRESH_PWHL_GAMES_INGESTED="${PWHL_GAMES_INGESTED}"
  export REFRESH_PWHL_GAMES_UNAVAILABLE="${PWHL_GAMES_UNAVAILABLE}" REFRESH_PWHL_FAIL_STEP="${PWHL_FAIL_STEP}"
  export REFRESH_PWHL_GATE="${PWHL_GATE}" REFRESH_PWHL_RECONCILIATION="${PWHL_RECONCILIATION}"
  export REFRESH_PWHL_SHIFTS_DEFERRED="${PWHL_SHIFTS_DEFERRED}" REFRESH_PWHL_SHIFTS_GIVEN_UP="${PWHL_SHIFTS_GIVEN_UP}"
  export REFRESH_PWHL_APPEARANCE_UNKNOWN_TOI="${PWHL_APPEARANCE_UNKNOWN_TOI}"

  export REFRESH_BUILD_RAN="${BUILD_RAN}" REFRESH_BUILD_OUTCOME="${BUILD_OUTCOME}"
  export REFRESH_BUILD_FAIL_STEP="${BUILD_FAIL_STEP}"
  export REFRESH_SWAP_OUTCOME="${SWAP_OUTCOME}"

  uv run --project "${PIPELINE_DIR}" python "${BUILD_STATUS_SCRIPT}" > "${STATUS_FILE}"
}

main() {
  setup_path
  self_heal_dist

  if [ "${ROLLBACK}" -eq 1 ]; then
    check_not_root
    acquire_lock
    do_rollback
    exit "${EXIT_OK}"
  fi

  if [ "${CANARY}" -eq 1 ]; then
    run_canary_mode
    # run_canary_mode always exits itself; nothing after this runs.
  fi

  check_not_root
  require_tool uv
  require_tool node
  require_tool npm

  acquire_lock
  load_config
  rotate_logs "${REFRESH_LOG_RETENTION_DAYS}"

  REQUESTED_LEAGUES="$(resolve_requested_leagues)"
  START_ISO="$(iso_now)"

  if [ "${DRY_RUN}" -eq 1 ]; then
    log "DRY RUN -- no live calls, no build, no swap will be performed."
    local skip
    skip="$(should_skip_for_min_interval)"
    if [ "${skip}" = "1" ]; then
      log "Would SKIP: last refresh started less than ${REFRESH_MIN_HOURS}h ago (use --force to override)."
    else
      local league team cap
      for league in ${REQUESTED_LEAGUES}; do
        team="$(league_team "${league}")"
        cap="$(league_cap "${league}")"
        log "Would run: league=${league} team=${team} max_calls=${cap} catch_up=${CATCH_UP}"
      done
      if [ "${NO_BUILD}" -eq 1 ]; then
        log "Would skip the site build (--no-build)."
      else
        log "Would build the site to staging, smoke-check it, and atomically swap it into site/dist/ on success."
      fi
    fi
    exit "${EXIT_OK}"
  fi

  local skip
  skip="$(should_skip_for_min_interval)"
  if [ "${skip}" = "1" ]; then
    log "Skipping: last refresh started less than ${REFRESH_MIN_HOURS}h ago (use --force to override)."
    exit "${EXIT_OK}"
  fi

  warn_if_placeholder_contact

  NHL_RAN=0; NHL_OUTCOME="skipped"; NHL_CALLS_USED=""; NHL_MAX_CALLS=""
  NHL_GAMES_INGESTED=""; NHL_GAMES_UNAVAILABLE=""; NHL_FAIL_STEP=""
  NHL_GATE=""; NHL_RECONCILIATION=""; NHL_SHIFTS_DEFERRED=""; NHL_SHIFTS_GIVEN_UP=""
  NHL_APPEARANCE_UNKNOWN_TOI=""
  PWHL_RAN=0; PWHL_OUTCOME="skipped"; PWHL_CALLS_USED=""; PWHL_MAX_CALLS=""
  PWHL_GAMES_INGESTED=""; PWHL_GAMES_UNAVAILABLE=""; PWHL_FAIL_STEP=""
  PWHL_GATE=""; PWHL_RECONCILIATION=""; PWHL_SHIFTS_DEFERRED=""; PWHL_SHIFTS_GIVEN_UP=""
  PWHL_APPEARANCE_UNKNOWN_TOI=""

  local league
  for league in ${REQUESTED_LEAGUES}; do
    run_one_league "${league}"
    case "${league}" in
      nhl)
        NHL_RAN=1; NHL_OUTCOME="${RESULT_OUTCOME}"; NHL_CALLS_USED="${RESULT_CALLS_USED}"
        NHL_MAX_CALLS="${RESULT_MAX_CALLS}"; NHL_GAMES_INGESTED="${RESULT_GAMES_INGESTED}"
        NHL_GAMES_UNAVAILABLE="${RESULT_GAMES_UNAVAILABLE}"; NHL_FAIL_STEP="${RESULT_FAIL_STEP}"
        NHL_GATE="${RESULT_GATE}"; NHL_RECONCILIATION="${RESULT_RECONCILIATION}"
        NHL_SHIFTS_DEFERRED="${RESULT_SHIFTS_DEFERRED}"; NHL_SHIFTS_GIVEN_UP="${RESULT_SHIFTS_GIVEN_UP}"
        NHL_APPEARANCE_UNKNOWN_TOI="${RESULT_APPEARANCE_UNKNOWN_TOI}"
        ;;
      pwhl)
        PWHL_RAN=1; PWHL_OUTCOME="${RESULT_OUTCOME}"; PWHL_CALLS_USED="${RESULT_CALLS_USED}"
        PWHL_MAX_CALLS="${RESULT_MAX_CALLS}"; PWHL_GAMES_INGESTED="${RESULT_GAMES_INGESTED}"
        PWHL_GAMES_UNAVAILABLE="${RESULT_GAMES_UNAVAILABLE}"; PWHL_FAIL_STEP="${RESULT_FAIL_STEP}"
        PWHL_GATE="${RESULT_GATE}"; PWHL_RECONCILIATION="${RESULT_RECONCILIATION}"
        PWHL_SHIFTS_DEFERRED="${RESULT_SHIFTS_DEFERRED}"; PWHL_SHIFTS_GIVEN_UP="${RESULT_SHIFTS_GIVEN_UP}"
        PWHL_APPEARANCE_UNKNOWN_TOI="${RESULT_APPEARANCE_UNKNOWN_TOI}"
        ;;
    esac
  done

  BUILD_RAN=0; BUILD_OUTCOME="skipped"; BUILD_FAIL_STEP=""
  SWAP_OUTCOME="skipped"
  if [ "${NO_BUILD}" -eq 1 ]; then
    log "Skipping site build (--no-build)."
  else
    BUILD_RAN=1
    if build_site && smoke_check "${STAGING_DIR}"; then
      BUILD_OUTCOME="ok"
      if atomic_swap; then
        SWAP_OUTCOME="ok"
      else
        SWAP_OUTCOME="failed"
      fi
    else
      BUILD_OUTCOME="failed"
      BUILD_FAIL_STEP="build_or_smoke_check"
      SWAP_OUTCOME="skipped"
      log_err "Build or smoke check failed -- live site/dist/ left untouched."
      rm -rf "${STAGING_DIR}"
    fi
  fi

  local successes=0 failures=0 o
  for league in ${REQUESTED_LEAGUES}; do
    case "${league}" in
      nhl) o="${NHL_OUTCOME}" ;;
      pwhl) o="${PWHL_OUTCOME}" ;;
    esac
    if [ "${o}" = "ok" ]; then successes=$((successes + 1)); else failures=$((failures + 1)); fi
  done
  if [ "${BUILD_RAN}" -eq 1 ]; then
    if [ "${BUILD_OUTCOME}" = "ok" ] && [ "${SWAP_OUTCOME}" = "ok" ]; then
      successes=$((successes + 1))
    else
      failures=$((failures + 1))
    fi
  fi

  if [ "${failures}" -eq 0 ]; then
    OVERALL_OUTCOME="ok"
  elif [ "${successes}" -eq 0 ]; then
    OVERALL_OUTCOME="failed"
  else
    OVERALL_OUTCOME="partial"
  fi

  write_status_file

  if [ "${OVERALL_OUTCOME}" != "ok" ]; then
    {
      echo "wingdex refresh.sh outcome: ${OVERALL_OUTCOME}"
      echo "at: $(iso_now)"
      echo "see: ${STATUS_FILE}"
      echo "log: ${LOG_FILE}"
    } > "${LAST_FAILURE_FILE}"
    notify_failure_macos "refresh ${OVERALL_OUTCOME} -- see logs/LAST-FAILURE.txt"
    log_err "Run finished with outcome: ${OVERALL_OUTCOME}"
    exit "${EXIT_RUN_FAILED}"
  fi

  rm -f "${LAST_FAILURE_FILE}"
  log "Run finished with outcome: ok"
  exit "${EXIT_OK}"
}

main "$@"
