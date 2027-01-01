#!/usr/bin/env bash
# Offline tests for scripts/refresh.sh. Zero live calls, zero real site
# builds: a stubbed uv/node/npm/osascript (scripts/tests/stubs/) sits ahead
# of the real ones on PATH for the one call that would otherwise be a real
# NHL/PWHL API fetch (`wingdex-pipeline run --source live`) and the one that
# would otherwise be a real Astro build (`npm run build`). Every OTHER call
# the script makes (config validation, the min-interval check, the
# status-JSON builder) is pure offline Python against the REAL pipeline/
# directory (via a symlink in each fake repo), so those paths are exercised
# for real, not re-implemented in a stub.
#
# Run with: bash scripts/tests/test_refresh.sh
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
STUB_BIN_SRC="${REPO_ROOT}/scripts/tests/stubs"
REAL_UV_BIN="$(command -v uv)"

PASS=0
FAIL=0
FAILED_NAMES=""

pass() { PASS=$((PASS + 1)); }
fail() {
  FAIL=$((FAIL + 1))
  FAILED_NAMES="${FAILED_NAMES}
  - $1"
  echo "FAIL: $1"
}

assert_eq() {
  if [ "$2" = "$3" ]; then pass; else fail "$1 (expected [$2] got [$3])"; fi
}
assert_contains() {
  case "$2" in
    *"$3"*) pass ;;
    *) fail "$1 (expected output to contain [$3]); got:
$2" ;;
  esac
}
assert_not_contains() {
  case "$2" in
    *"$3"*) fail "$1 (expected output NOT to contain [$3]); got:
$2" ;;
    *) pass ;;
  esac
}
assert_file_exists() {
  if [ -f "$2" ]; then pass; else fail "$1 (expected file to exist: $2)"; fi
}
assert_file_missing() {
  if [ ! -e "$2" ]; then pass; else fail "$1 (expected file to be absent: $2)"; fi
}
assert_dir_missing() {
  if [ ! -d "$2" ]; then pass; else fail "$1 (expected directory to be absent: $2)"; fi
}

# ---------------------------------------------------------------------------
# Fake repo: just enough real structure for refresh.sh to find everything
# it looks for, relative to ITS OWN location. pipeline/ is a real symlink
# to the real pipeline/ (so config validation / status-JSON building are
# exercised for real); site/ is a plain empty directory (npm is stubbed, so
# no real package.json is needed).
# ---------------------------------------------------------------------------
make_fake_repo() {
  local dir
  dir="$(mktemp -d "${TMPDIR:-/tmp}/wingdex-refresh-test.XXXXXX")"
  mkdir -p "${dir}/scripts" "${dir}/site" "${dir}/config"
  cp "${REPO_ROOT}/scripts/refresh.sh" "${dir}/scripts/refresh.sh"
  cp "${REPO_ROOT}/scripts/build_status_json.py" "${dir}/scripts/build_status_json.py"
  chmod +x "${dir}/scripts/refresh.sh" "${dir}/scripts/build_status_json.py"
  cp "${REPO_ROOT}/config/refresh.json" "${dir}/config/refresh.json"
  cp "${REPO_ROOT}/config/refresh.schema.json" "${dir}/config/refresh.schema.json"
  ln -s "${REPO_ROOT}/pipeline" "${dir}/pipeline"
  printf '%s' "${dir}"
}

make_stub_bin() {
  local repo="$1" stub_bin="$1/.stubbin"
  mkdir -p "${stub_bin}"
  cp "${STUB_BIN_SRC}/uv" "${stub_bin}/uv"
  cp "${STUB_BIN_SRC}/node" "${stub_bin}/node"
  cp "${STUB_BIN_SRC}/npm" "${stub_bin}/npm"
  cp "${STUB_BIN_SRC}/osascript" "${stub_bin}/osascript"
  chmod +x "${stub_bin}"/*
}

RUN_OUT=""
RUN_EXIT=""

run_refresh() {
  local repo="$1"
  shift
  RUN_OUT="$(
    PATH="${repo}/.stubbin:${PATH}" \
    WINGDEX_TEST_REAL_UV="${REAL_UV_BIN}" \
    WINGDEX_TEST_CAPTURE_DIR="${repo}/.capture" \
    "${repo}/scripts/refresh.sh" "$@" 2>&1
  )"
  RUN_EXIT=$?
}

cleanup_repo() { rm -rf "$1"; }

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

test_refuse_root() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_REFRESH_FAKE_UID=0 run_refresh "${repo}" --dry-run
  assert_eq "refuse_root: exit code is EXIT_ROOT (3)" "3" "${RUN_EXIT}"
  assert_contains "refuse_root: message" "${RUN_OUT}" "Refusing to run as root"
  cleanup_repo "${repo}"
}

test_tool_missing_fails_closed() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_REFRESH_FORCE_MISSING_TOOL=node run_refresh "${repo}" --dry-run
  assert_eq "tool_missing: exit code is EXIT_TOOL_MISSING (4)" "4" "${RUN_EXIT}"
  assert_contains "tool_missing: message" "${RUN_OUT}" "'node' not found"
  cleanup_repo "${repo}"
}

test_invalid_config_fails_closed() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  echo '{"this is": "not a valid refresh config"}' > "${repo}/config/refresh.json"
  run_refresh "${repo}" --dry-run
  assert_eq "invalid_config: exit code is EXIT_BAD_CONFIG (5)" "5" "${RUN_EXIT}"
  assert_contains "invalid_config: message" "${RUN_OUT}" "Invalid or unreadable"
  cleanup_repo "${repo}"
}

test_lock_contention() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  sleep 30 &
  local holder_pid=$!
  mkdir -p "${repo}/.refresh.lock"
  echo "${holder_pid}" > "${repo}/.refresh.lock/pid"
  run_refresh "${repo}" --dry-run
  kill "${holder_pid}" 2>/dev/null || true
  wait "${holder_pid}" 2>/dev/null || true
  assert_eq "lock_contention: exit code is EXIT_OK (0)" "0" "${RUN_EXIT}"
  assert_contains "lock_contention: message" "${RUN_OUT}" "already running"
  cleanup_repo "${repo}"
}

test_stale_lock_is_removed() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  mkdir -p "${repo}/.refresh.lock"
  echo "999999" > "${repo}/.refresh.lock/pid"  # a pid almost certainly not running
  run_refresh "${repo}" --dry-run
  assert_eq "stale_lock: exit code is EXIT_OK (0)" "0" "${RUN_EXIT}"
  assert_contains "stale_lock: message" "${RUN_OUT}" "stale lock"
  cleanup_repo "${repo}"
}

test_dry_run_makes_zero_live_calls() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  run_refresh "${repo}" --dry-run
  assert_eq "dry_run: exit code is EXIT_OK (0)" "0" "${RUN_EXIT}"
  assert_contains "dry_run: plan printed" "${RUN_OUT}" "Would run"
  assert_file_missing "dry_run: no nhl pipeline invocation" "${repo}/.capture/nhl.invoked"
  assert_file_missing "dry_run: no pwhl pipeline invocation" "${repo}/.capture/pwhl.invoked"
  assert_file_missing "dry_run: no status file written" "${repo}/data/last-refresh.json"
  assert_dir_missing "dry_run: no staging dir left behind" "${repo}/site/dist.staging"
  assert_dir_missing "dry_run: no dist dir built" "${repo}/site/dist"
  cleanup_repo "${repo}"
}

test_caps_read_from_config_and_passed_through() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build
  assert_eq "caps: normal run exit code" "0" "${RUN_EXIT}"
  assert_contains "caps: nhl normal cap passed through" \
    "$(cat "${repo}/.capture/nhl.invoked" 2>/dev/null)" "max_calls=70"
  assert_contains "caps: pwhl normal cap passed through" \
    "$(cat "${repo}/.capture/pwhl.invoked" 2>/dev/null)" "max_calls=22"

  rm -rf "${repo}/.capture"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build --catch-up --force
  assert_eq "caps: catch-up run exit code" "0" "${RUN_EXIT}"
  assert_contains "caps: nhl catch-up cap passed through" \
    "$(cat "${repo}/.capture/nhl.invoked" 2>/dev/null)" "max_calls=165"
  assert_contains "caps: pwhl catch-up cap passed through" \
    "$(cat "${repo}/.capture/pwhl.invoked" 2>/dev/null)" "max_calls=42"
  cleanup_repo "${repo}"
}

test_shift_retry_flags_passed_for_nhl_only() {
  # config/refresh.json's leagues.nhl.shift_retry (game-gated-refresh
  # task, 2026-12-30) -- refresh.sh must splice --shift-retry-max-games/
  # --shift-retry-max-age-days into the NHL invocation (from the real
  # committed config this fake repo copies) and NEVER into PWHL's,
  # which has no such block.
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build
  assert_eq "shift_retry_flags: exit code" "0" "${RUN_EXIT}"
  assert_contains "shift_retry_flags: nhl gets max-games" \
    "$(cat "${repo}/.capture/nhl.invoked" 2>/dev/null)" "shift_retry_max_games=5"
  assert_contains "shift_retry_flags: nhl gets max-age-days" \
    "$(cat "${repo}/.capture/nhl.invoked" 2>/dev/null)" "shift_retry_max_age_days=45"
  assert_contains "shift_retry_flags: pwhl gets neither" \
    "$(cat "${repo}/.capture/pwhl.invoked" 2>/dev/null)" "shift_retry_max_games="
  assert_not_contains "shift_retry_flags: pwhl max-games is empty" \
    "$(cat "${repo}/.capture/pwhl.invoked" 2>/dev/null)" "shift_retry_max_games=5"
  cleanup_repo "${repo}"
}

test_max_days_since_full_refresh_passed_to_both_leagues() {
  # Gate-semantics task (2026-12-30), config/refresh.json's top-level
  # max_days_since_full_refresh -- UNLIKE shift_retry (NHL-only), this
  # must be spliced into BOTH leagues' invocations from the real
  # committed config this fake repo copies.
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build
  assert_eq "max_days_since_full_refresh: exit code" "0" "${RUN_EXIT}"
  assert_contains "max_days_since_full_refresh: nhl gets the flag" \
    "$(cat "${repo}/.capture/nhl.invoked" 2>/dev/null)" "max_days_since_full_refresh=2"
  assert_contains "max_days_since_full_refresh: pwhl gets the flag" \
    "$(cat "${repo}/.capture/pwhl.invoked" 2>/dev/null)" "max_days_since_full_refresh=2"
  cleanup_repo "${repo}"
}

test_persisted_reconciliation_mismatch_marks_league_partial() {
  # Team-record-reconciliation task (2026-12-30): the pipeline itself
  # still exits 0 (every document it wrote is individually valid) but
  # reports reconciliation="persisted_mismatch" in its json-summary --
  # refresh.sh must surface that league's own outcome as "partial", not
  # silently fold it into "ok".
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_NHL_RECONCILIATION=persisted_mismatch \
    WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build
  assert_eq "reconciliation_partial: overall exit code is non-zero" "1" "${RUN_EXIT}"
  assert_contains "reconciliation_partial: nhl outcome in log" "${RUN_OUT}" "partial: team-record completeness mismatch persisted"
  local status; status="$(cat "${repo}/data/last-refresh.json" 2>/dev/null)"
  assert_contains "reconciliation_partial: nhl league outcome is partial" "${status}" '"outcome": "partial"'
  assert_contains "reconciliation_partial: nhl reconciliation field recorded" "${status}" '"reconciliation": "persisted_mismatch"'
  cleanup_repo "${repo}"
}

test_retried_ok_reconciliation_is_still_an_ok_outcome() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_NHL_RECONCILIATION=retried_ok \
    WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build
  assert_eq "reconciliation_retried_ok: overall exit code" "0" "${RUN_EXIT}"
  local status; status="$(cat "${repo}/data/last-refresh.json" 2>/dev/null)"
  assert_contains "reconciliation_retried_ok: reconciliation field recorded" "${status}" '"reconciliation": "retried_ok"'
  cleanup_repo "${repo}"
}

test_gate_field_recorded_in_status_file() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_NHL_GATE=light \
    WINGDEX_TEST_PWHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_GATE=light \
    run_refresh "${repo}" --no-build
  assert_eq "gate_field: exit code" "0" "${RUN_EXIT}"
  local status; status="$(cat "${repo}/data/last-refresh.json" 2>/dev/null)"
  assert_contains "gate_field: nhl light gate recorded" "${status}" '"gate": "light"'
  cleanup_repo "${repo}"
}

test_placeholder_contact_warns_on_a_real_run_not_on_dry_run() {
  # User-Agent-contact task (2026-12-30): config/contact.json's
  # user_agent_contact_url is still the placeholder as of this task --
  # this exercises the REAL contact_config.py --check call (not
  # stubbed). io_paths.py's CONTACT_CONFIG_PATH is derived from its
  # own __file__ location, which resolves through this fake repo's
  # pipeline/ symlink back to the REAL repo root -- so this always
  # checks the real committed config/contact.json, by construction,
  # regardless of what (if anything) lives under this fake repo's own
  # config/ directory.
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"

  run_refresh "${repo}" --dry-run
  assert_eq "placeholder_contact_dry_run: exit code" "0" "${RUN_EXIT}"
  assert_not_contains "placeholder_contact_dry_run: no warning on --dry-run" \
    "${RUN_OUT}" "still the placeholder"

  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build
  assert_eq "placeholder_contact_real_run: exit code" "0" "${RUN_EXIT}"
  assert_contains "placeholder_contact_real_run: warns loudly" "${RUN_OUT}" "still the placeholder"
  assert_contains "placeholder_contact_real_run: still succeeds (advisory only)" \
    "${RUN_OUT}" "Run finished with outcome: ok"
  cleanup_repo "${repo}"
}

test_min_interval_skip_and_force_override() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build
  assert_eq "min_interval: first run exit code" "0" "${RUN_EXIT}"

  run_refresh "${repo}" --no-build
  assert_eq "min_interval: too-soon run still exits OK" "0" "${RUN_EXIT}"
  assert_contains "min_interval: skip message shown" "${RUN_OUT}" "Skipping"

  rm -rf "${repo}/.capture"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build --force
  assert_eq "min_interval: forced run exit code" "0" "${RUN_EXIT}"
  assert_not_contains "min_interval: forced run does not skip" "${RUN_OUT}" "Skipping:"
  assert_file_exists "min_interval: forced run actually invoked nhl" "${repo}/.capture/nhl.invoked"
  cleanup_repo "${repo}"
}

test_one_league_failing_does_not_block_the_other() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_BEHAVIOR=fail WINGDEX_TEST_NHL_CALLS_USED=17 WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build
  assert_eq "partial: overall exit code is non-zero" "1" "${RUN_EXIT}"
  assert_file_exists "partial: pwhl still ran despite nhl failing" "${repo}/.capture/pwhl.invoked"
  local status; status="$(cat "${repo}/data/last-refresh.json" 2>/dev/null)"
  assert_contains "partial: status file outcome is partial" "${status}" '"outcome": "partial"'
  assert_contains "partial: nhl outcome recorded as failed" "${status}" '"outcome": "failed"'
  assert_file_exists "partial: LAST-FAILURE.txt written" "${repo}/logs/LAST-FAILURE.txt"
  # Crash-accounting task (2026-12-30): the failed league's calls_used
  # must still be reported from the durable call-count file, never
  # blank/null, even though --json-summary itself was never written
  # for this league (the stub's "fail" path mirrors a real crash: no
  # json_summary, but the durable file still holds 17).
  assert_contains "partial: nhl calls_used recorded from durable file despite crash" "${status}" '"calls_used": 17'
  cleanup_repo "${repo}"
}

test_both_leagues_failing_is_outcome_failed() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_BEHAVIOR=fail WINGDEX_TEST_PWHL_BEHAVIOR=fail \
    run_refresh "${repo}" --no-build
  assert_eq "all_failed: overall exit code is non-zero" "1" "${RUN_EXIT}"
  local status; status="$(cat "${repo}/data/last-refresh.json" 2>/dev/null)"
  assert_contains "all_failed: status file outcome is failed" "${status}" '"outcome": "failed"'
  cleanup_repo "${repo}"
}

test_build_failure_leaves_live_dist_untouched() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  mkdir -p "${repo}/site/dist"
  echo "PRE-EXISTING-BUILD" > "${repo}/site/dist/index.html"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok WINGDEX_TEST_BUILD_BEHAVIOR=fail \
    run_refresh "${repo}"
  assert_eq "build_failure: overall exit code is non-zero" "1" "${RUN_EXIT}"
  assert_eq "build_failure: dist/ untouched" "PRE-EXISTING-BUILD" "$(cat "${repo}/site/dist/index.html")"
  assert_dir_missing "build_failure: no leftover staging dir" "${repo}/site/dist.staging"
  cleanup_repo "${repo}"
}

test_smoke_check_failure_blocks_swap() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  mkdir -p "${repo}/site/dist"
  echo "PRE-EXISTING-BUILD" > "${repo}/site/dist/index.html"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok WINGDEX_TEST_BUILD_BEHAVIOR=ok \
    WINGDEX_TEST_BUILD_SMOKE_DEFECT=inline_style \
    run_refresh "${repo}"
  assert_eq "smoke_fail: overall exit code is non-zero" "1" "${RUN_EXIT}"
  assert_eq "smoke_fail: dist/ untouched" "PRE-EXISTING-BUILD" "$(cat "${repo}/site/dist/index.html")"
  assert_contains "smoke_fail: inline style detected" "${RUN_OUT}" "inline style"
  cleanup_repo "${repo}"
}

test_smoke_check_catches_missing_player_page() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok WINGDEX_TEST_BUILD_BEHAVIOR=ok \
    WINGDEX_TEST_BUILD_SMOKE_DEFECT=missing_player_page \
    run_refresh "${repo}"
  assert_eq "smoke_player: overall exit code is non-zero" "1" "${RUN_EXIT}"
  assert_contains "smoke_player: message" "${RUN_OUT}" "no NHL player page"
  cleanup_repo "${repo}"
}

test_atomic_swap_keeps_exactly_one_previous_build() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  mkdir -p "${repo}/site/dist"
  echo "BUILD-0" > "${repo}/site/dist/index.html"

  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok WINGDEX_TEST_BUILD_BEHAVIOR=ok \
    run_refresh "${repo}"
  assert_eq "swap1: exit code" "0" "${RUN_EXIT}"
  assert_contains "swap1: dist now holds the new build" "$(cat "${repo}/site/dist/index.html")" "stub page"
  assert_eq "swap1: dist.prev holds BUILD-0" "BUILD-0" "$(cat "${repo}/site/dist.prev/index.html")"

  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok WINGDEX_TEST_BUILD_BEHAVIOR=ok \
    run_refresh "${repo}" --force
  assert_eq "swap2: exit code" "0" "${RUN_EXIT}"
  assert_not_contains "swap2: only one previous build is ever kept" \
    "$(cat "${repo}/site/dist.prev/index.html" 2>/dev/null)" "BUILD-0"
  cleanup_repo "${repo}"
}

test_rollback_swaps_back() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  mkdir -p "${repo}/site/dist" "${repo}/site/dist.prev"
  echo "CURRENT" > "${repo}/site/dist/index.html"
  echo "OLDER" > "${repo}/site/dist.prev/index.html"

  run_refresh "${repo}" --rollback
  assert_eq "rollback: exit code" "0" "${RUN_EXIT}"
  assert_contains "rollback: message" "${RUN_OUT}" "Rolled back"
  assert_eq "rollback: dist now serves the older build" "OLDER" "$(cat "${repo}/site/dist/index.html")"
  assert_eq "rollback: dist.prev now holds what was current" "CURRENT" "$(cat "${repo}/site/dist.prev/index.html")"
  cleanup_repo "${repo}"
}

test_rollback_without_a_previous_build_fails_closed() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  run_refresh "${repo}" --rollback
  assert_eq "rollback_missing: exit code is EXIT_ROLLBACK_UNAVAILABLE (7)" "7" "${RUN_EXIT}"
  cleanup_repo "${repo}"
}

test_no_build_flag_skips_build_entirely() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build
  assert_eq "no_build: exit code" "0" "${RUN_EXIT}"
  assert_dir_missing "no_build: no dist/ created" "${repo}/site/dist"
  cleanup_repo "${repo}"
}

test_status_file_has_the_documented_shape() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build
  assert_eq "status_shape: exit code" "0" "${RUN_EXIT}"
  local check
  check="$("${REAL_UV_BIN}" run --project "${REPO_ROOT}/pipeline" python - "${repo}/data/last-refresh.json" <<'PY'
import json, sys
with open(sys.argv[1]) as f:
    doc = json.load(f)
required_top = {"start", "end", "outcome", "dry_run", "catch_up", "leagues", "build", "swap"}
assert required_top <= doc.keys(), doc.keys()
assert set(doc["leagues"].keys()) == {"nhl", "pwhl"}
required_league = {
    "ran", "outcome", "calls_used", "max_calls", "games_ingested", "games_unavailable",
    "fail_step", "gate", "reconciliation", "shifts_deferred", "shifts_given_up",
    "appearance_unknown_toi_count",
}
for lg in ("nhl", "pwhl"):
    assert set(doc["leagues"][lg].keys()) == required_league, (lg, doc["leagues"][lg].keys())
assert doc["leagues"]["nhl"]["calls_used"] == 10
assert doc["leagues"]["pwhl"]["calls_used"] == 5
print("OK")
PY
)"
  assert_contains "status_shape: documented shape + real values" "${check}" "OK"
  cleanup_repo "${repo}"
}

test_log_rotation_deletes_old_logs() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  mkdir -p "${repo}/logs"
  : > "${repo}/logs/refresh-20200101.log"
  touch -t 202001010000 "${repo}/logs/refresh-20200101.log"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build
  assert_eq "log_rotation: exit code" "0" "${RUN_EXIT}"
  assert_file_missing "log_rotation: old (30+ day) log deleted" "${repo}/logs/refresh-20200101.log"
  cleanup_repo "${repo}"
}

test_failure_writes_last_failure_file_and_notifies() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_BEHAVIOR=fail WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build
  assert_file_exists "failure_notify: LAST-FAILURE.txt written" "${repo}/logs/LAST-FAILURE.txt"
  assert_file_exists "failure_notify: osascript notification fired" "${repo}/.capture/osascript.calls"
  cleanup_repo "${repo}"
}

test_success_removes_last_failure_file() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  mkdir -p "${repo}/logs"
  echo "stale failure from a previous run" > "${repo}/logs/LAST-FAILURE.txt"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build
  assert_eq "success_clears_failure: exit code" "0" "${RUN_EXIT}"
  assert_file_missing "success_clears_failure: LAST-FAILURE.txt removed" "${repo}/logs/LAST-FAILURE.txt"
  cleanup_repo "${repo}"
}

test_league_flag_restricts_to_one_league() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_BEHAVIOR=ok WINGDEX_TEST_PWHL_BEHAVIOR=ok \
    run_refresh "${repo}" --no-build --league nhl
  assert_eq "league_flag: exit code" "0" "${RUN_EXIT}"
  assert_file_exists "league_flag: nhl ran" "${repo}/.capture/nhl.invoked"
  assert_file_missing "league_flag: pwhl did not run" "${repo}/.capture/pwhl.invoked"
  cleanup_repo "${repo}"
}

test_unknown_league_is_a_usage_error() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  run_refresh "${repo}" --dry-run --league ahl
  assert_eq "unknown_league: exit code is EXIT_USAGE (64)" "64" "${RUN_EXIT}"
  cleanup_repo "${repo}"
}

test_canary_both_ok_makes_no_data_writes_no_build() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_CANARY_BEHAVIOR=ok WINGDEX_TEST_PWHL_CANARY_BEHAVIOR=ok \
    run_refresh "${repo}" --canary
  assert_eq "canary_ok: exit code is EXIT_OK (0)" "0" "${RUN_EXIT}"
  assert_contains "canary_ok: reports nhl http_status" "${RUN_OUT}" "http_status=200"
  assert_contains "canary_ok: reports the exact user agent" "${RUN_OUT}" "user_agent=wingdex-pipeline-test-stub/0.0"
  assert_file_missing "canary_ok: no nhl pipeline run invoked (games/peers untouched)" "${repo}/.capture/nhl.invoked"
  assert_file_missing "canary_ok: no pwhl pipeline run invoked" "${repo}/.capture/pwhl.invoked"
  assert_dir_missing "canary_ok: no staging build attempted" "${repo}/site/dist.staging"
  assert_dir_missing "canary_ok: no dist built" "${repo}/site/dist"
  assert_file_exists "canary_ok: status file written" "${repo}/data/last-refresh.json"
  local check
  check="$("${REAL_UV_BIN}" run --project "${REPO_ROOT}/pipeline" python - "${repo}/data/last-refresh.json" <<'PY'
import json, sys
with open(sys.argv[1]) as f:
    doc = json.load(f)
assert doc["canary"] is True, doc
assert doc["outcome"] == "ok", doc
assert doc["canary_results"]["nhl"] == {"ok": True, "http_status": 200, "error": None}, doc["canary_results"]
assert doc["canary_results"]["pwhl"] == {"ok": True, "http_status": 200, "error": None}, doc["canary_results"]
assert doc["leagues"]["nhl"]["ran"] is False, doc["leagues"]["nhl"]
assert doc["build"]["ran"] is False, doc["build"]
print("OK")
PY
)"
  assert_contains "canary_ok: status file shape" "${check}" "OK"
  cleanup_repo "${repo}"
}

test_canary_blocked_league_reports_and_fails() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_CANARY_BEHAVIOR=blocked WINGDEX_TEST_PWHL_CANARY_BEHAVIOR=ok \
    run_refresh "${repo}" --canary
  assert_eq "canary_blocked: exit code is EXIT_RUN_FAILED (1)" "1" "${RUN_EXIT}"
  assert_contains "canary_blocked: reports the 403" "${RUN_OUT}" "http_status=403"
  local check
  check="$("${REAL_UV_BIN}" run --project "${REPO_ROOT}/pipeline" python - "${repo}/data/last-refresh.json" <<'PY'
import json, sys
with open(sys.argv[1]) as f:
    doc = json.load(f)
assert doc["outcome"] == "failed", doc
assert doc["canary_results"]["nhl"]["ok"] is False, doc["canary_results"]
assert doc["canary_results"]["nhl"]["http_status"] == 403, doc["canary_results"]
assert doc["canary_results"]["pwhl"]["ok"] is True, doc["canary_results"]
print("OK")
PY
)"
  assert_contains "canary_blocked: status file records the block" "${check}" "OK"
  cleanup_repo "${repo}"
}

test_canary_unreachable_reports_no_status() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_CANARY_BEHAVIOR=unreachable WINGDEX_TEST_PWHL_CANARY_BEHAVIOR=ok \
    run_refresh "${repo}" --canary
  assert_eq "canary_unreachable: exit code is EXIT_RUN_FAILED (1)" "1" "${RUN_EXIT}"
  assert_contains "canary_unreachable: reports http_status=none" "${RUN_OUT}" "http_status=none"
  cleanup_repo "${repo}"
}

test_canary_ignores_min_interval_gate() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  # A status file claiming a refresh just started should normally
  # trigger the min-hours skip -- a canary must run anyway, every time.
  mkdir -p "${repo}/data"
  "${REAL_UV_BIN}" run --project "${REPO_ROOT}/pipeline" python - "${repo}/data/last-refresh.json" <<'PY'
import json, sys
from datetime import datetime, timezone
json.dump({"start": datetime.now(timezone.utc).isoformat()}, open(sys.argv[1], "w"))
PY
  WINGDEX_TEST_NHL_CANARY_BEHAVIOR=ok WINGDEX_TEST_PWHL_CANARY_BEHAVIOR=ok \
    run_refresh "${repo}" --canary
  assert_eq "canary_ignores_gate: exit code is EXIT_OK (0)" "0" "${RUN_EXIT}"
  assert_not_contains "canary_ignores_gate: never skipped for min-interval" "${RUN_OUT}" "Skipping"
  cleanup_repo "${repo}"
}

test_canary_respects_league_flag() {
  local repo; repo="$(make_fake_repo)"; make_stub_bin "${repo}"
  WINGDEX_TEST_NHL_CANARY_BEHAVIOR=ok \
    run_refresh "${repo}" --canary --league nhl
  assert_eq "canary_league_flag: exit code" "0" "${RUN_EXIT}"
  assert_contains "canary_league_flag: probed nhl" "${RUN_OUT}" "[nhl] canary"
  assert_not_contains "canary_league_flag: never probed pwhl" "${RUN_OUT}" "[pwhl] canary"
  cleanup_repo "${repo}"
}

# ---------------------------------------------------------------------------
# Run everything
# ---------------------------------------------------------------------------
for t in \
  test_refuse_root \
  test_tool_missing_fails_closed \
  test_invalid_config_fails_closed \
  test_lock_contention \
  test_stale_lock_is_removed \
  test_dry_run_makes_zero_live_calls \
  test_caps_read_from_config_and_passed_through \
  test_shift_retry_flags_passed_for_nhl_only \
  test_max_days_since_full_refresh_passed_to_both_leagues \
  test_persisted_reconciliation_mismatch_marks_league_partial \
  test_retried_ok_reconciliation_is_still_an_ok_outcome \
  test_gate_field_recorded_in_status_file \
  test_placeholder_contact_warns_on_a_real_run_not_on_dry_run \
  test_min_interval_skip_and_force_override \
  test_one_league_failing_does_not_block_the_other \
  test_both_leagues_failing_is_outcome_failed \
  test_build_failure_leaves_live_dist_untouched \
  test_smoke_check_failure_blocks_swap \
  test_smoke_check_catches_missing_player_page \
  test_atomic_swap_keeps_exactly_one_previous_build \
  test_rollback_swaps_back \
  test_rollback_without_a_previous_build_fails_closed \
  test_no_build_flag_skips_build_entirely \
  test_status_file_has_the_documented_shape \
  test_log_rotation_deletes_old_logs \
  test_failure_writes_last_failure_file_and_notifies \
  test_success_removes_last_failure_file \
  test_league_flag_restricts_to_one_league \
  test_unknown_league_is_a_usage_error \
  test_canary_both_ok_makes_no_data_writes_no_build \
  test_canary_blocked_league_reports_and_fails \
  test_canary_unreachable_reports_no_status \
  test_canary_ignores_min_interval_gate \
  test_canary_respects_league_flag \
; do
  echo "--- ${t} ---"
  "${t}"
done

echo
echo "============================================================"
echo "refresh.sh offline tests: ${PASS} passed, ${FAIL} failed"
if [ "${FAIL}" -gt 0 ]; then
  echo "Failed:${FAILED_NAMES}"
  exit 1
fi
exit 0
