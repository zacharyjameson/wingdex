#!/usr/bin/env bash
# Offline tests for scripts/state-{save,restore,init}.sh against a local
# BARE git repository reached over a file:// remote -- no network, no
# SSH, no GitHub. Exercises the exact same code paths a real
# git@github.com:... remote would (git clone/push), just over a
# transport that needs no key/known_hosts, per those scripts' own design
# (WINGDEX_STATE_SSH_KEY_PATH/WINGDEX_STATE_KNOWN_HOSTS are simply unset
# for a file:// remote).
#
# Run with: bash scripts/tests/test_state.sh

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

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
assert_file_exists() {
  if [ -f "$2" ]; then pass; else fail "$1 (expected file to exist: $2)"; fi
}
assert_dir_exists() {
  if [ -d "$2" ]; then pass; else fail "$1 (expected dir to exist: $2)"; fi
}
assert_dir_missing() {
  if [ ! -e "$2" ]; then pass; else fail "$1 (expected absent: $2)"; fi
}

# ---------------------------------------------------------------------------
# A fake "repo root" with just scripts/ (real, symlinked) and a data/ dir
# we control per test -- state-{save,restore}.sh resolve REPO_ROOT/DATA_DIR
# from their own script location, same trick test_refresh.sh uses.
# ---------------------------------------------------------------------------
make_fake_repo() {
  local dir
  dir="$(mktemp -d "${TMPDIR:-/tmp}/wingdex-state-test.XXXXXX")"
  mkdir -p "${dir}/scripts" "${dir}/data"
  ln -s "${REPO_ROOT}/pipeline" "${dir}/pipeline"
  cp "${REPO_ROOT}/scripts/state-save.sh" "${dir}/scripts/state-save.sh"
  cp "${REPO_ROOT}/scripts/state-restore.sh" "${dir}/scripts/state-restore.sh"
  cp "${REPO_ROOT}/scripts/state-init.sh" "${dir}/scripts/state-init.sh"
  chmod +x "${dir}"/scripts/*.sh
  printf '%s' "${dir}"
}

make_bare_remote() {
  local dir
  dir="$(mktemp -d "${TMPDIR:-/tmp}/wingdex-state-bare.XXXXXX")"
  git init --quiet --bare "${dir}" >/dev/null
  printf '%s' "${dir}"
}

cleanup() { rm -rf "$1"; }

OUT=""
EXIT=0
run_save() {
  local repo="$1" remote="$2"; shift 2
  OUT="$(WINGDEX_STATE_REMOTE="file://${remote}" "${repo}/scripts/state-save.sh" "$@" 2>&1)"
  EXIT=$?
}
run_restore() {
  local repo="$1" remote="$2"; shift 2
  OUT="$(WINGDEX_STATE_REMOTE="file://${remote}" "${repo}/scripts/state-restore.sh" "$@" 2>&1)"
  EXIT=$?
}

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

test_save_requires_remote() {
  local repo; repo="$(make_fake_repo)"
  mkdir -p "${repo}/data/nhl/det/games"
  echo '{}' > "${repo}/data/nhl/det/games/1.json"
  OUT="$(env -u WINGDEX_STATE_REMOTE "${repo}/scripts/state-save.sh" 2>&1)"; EXIT=$?
  assert_eq "save_requires_remote: exit 2" "2" "${EXIT}"
  assert_contains "save_requires_remote: message" "${OUT}" "WINGDEX_STATE_REMOTE is required"
  cleanup "${repo}"
}

test_restore_requires_remote() {
  local repo; repo="$(make_fake_repo)"
  OUT="$(env -u WINGDEX_STATE_REMOTE "${repo}/scripts/state-restore.sh" 2>&1)"; EXIT=$?
  assert_eq "restore_requires_remote: exit 2" "2" "${EXIT}"
  cleanup "${repo}"
}

test_ssh_key_without_known_hosts_refused() {
  local repo; repo="$(make_fake_repo)"
  mkdir -p "${repo}/data/nhl"
  echo '{}' > "${repo}/data/nhl/x.json"
  OUT="$(WINGDEX_STATE_REMOTE="git@example.invalid:x/y.git" WINGDEX_STATE_SSH_KEY_PATH=/tmp/fake-key \
    "${repo}/scripts/state-save.sh" 2>&1)"
  EXIT=$?
  assert_eq "ssh_no_known_hosts: exit 2" "2" "${EXIT}"
  assert_contains "ssh_no_known_hosts: message" "${OUT}" "pinned known_hosts"
  cleanup "${repo}"
}

test_save_then_restore_round_trips() {
  local repo remote; repo="$(make_fake_repo)"; remote="$(make_bare_remote)"
  mkdir -p "${repo}/data/nhl/det/games" "${repo}/data/pwhl/det/games"
  echo '{"a": 1}' > "${repo}/data/nhl/det/games/2026020001.json"
  echo '{"b": 2}' > "${repo}/data/pwhl/det/games/400.json"
  run_save "${repo}" "${remote}"
  assert_eq "round_trip: save exit 0" "0" "${EXIT}"
  assert_contains "round_trip: save reports pushing" "${OUT}" "Pushing snapshot"

  local repo2; repo2="$(make_fake_repo)"
  run_restore "${repo2}" "${remote}"
  assert_eq "round_trip: restore exit 0" "0" "${EXIT}"
  assert_file_exists "round_trip: nhl game restored" "${repo2}/data/nhl/det/games/2026020001.json"
  assert_file_exists "round_trip: pwhl game restored" "${repo2}/data/pwhl/det/games/400.json"
  assert_contains "round_trip: nhl content intact" "$(cat "${repo2}/data/nhl/det/games/2026020001.json")" '"a": 1'
  cleanup "${repo}"; cleanup "${repo2}"; cleanup "${remote}"
}

test_restore_never_touches_schema_or_other_top_level_files() {
  local repo remote; repo="$(make_fake_repo)"; remote="$(make_bare_remote)"
  mkdir -p "${repo}/data/nhl"
  echo '{}' > "${repo}/data/nhl/x.json"
  run_save "${repo}" "${remote}"
  assert_eq "no_touch_schema: save exit 0" "0" "${EXIT}"

  local repo2; repo2="$(make_fake_repo)"
  mkdir -p "${repo2}/data/schema"
  echo '{"keep": "me"}' > "${repo2}/data/schema/whatever.schema.json"
  echo '{"keep": "me too"}' > "${repo2}/data/league_capabilities.json"
  echo '{"outcome": "ok"}' > "${repo2}/data/last-refresh.json"
  run_restore "${repo2}" "${remote}"
  assert_eq "no_touch_schema: restore exit 0" "0" "${EXIT}"
  assert_file_exists "no_touch_schema: schema file untouched" "${repo2}/data/schema/whatever.schema.json"
  assert_contains "no_touch_schema: schema content untouched" "$(cat "${repo2}/data/schema/whatever.schema.json")" "keep"
  assert_file_exists "no_touch_schema: league_capabilities.json untouched" "${repo2}/data/league_capabilities.json"
  assert_file_exists "no_touch_schema: last-refresh.json untouched" "${repo2}/data/last-refresh.json"
  cleanup "${repo}"; cleanup "${repo2}"; cleanup "${remote}"
}

test_restore_replaces_stale_local_files_not_in_remote() {
  # A file that existed locally under data/nhl/ but is NOT in the
  # restored snapshot must be gone afterward -- restore replaces each
  # league's tree wholesale, it doesn't merge.
  local repo remote; repo="$(make_fake_repo)"; remote="$(make_bare_remote)"
  mkdir -p "${repo}/data/nhl/det/games"
  echo '{}' > "${repo}/data/nhl/det/games/keep.json"
  run_save "${repo}" "${remote}"
  assert_eq "replaces_stale: save exit 0" "0" "${EXIT}"

  local repo2; repo2="$(make_fake_repo)"
  mkdir -p "${repo2}/data/nhl/det/games"
  echo '{}' > "${repo2}/data/nhl/det/games/stale-local-only.json"
  run_restore "${repo2}" "${remote}"
  assert_eq "replaces_stale: restore exit 0" "0" "${EXIT}"
  assert_file_exists "replaces_stale: remote's file present" "${repo2}/data/nhl/det/games/keep.json"
  if [ -f "${repo2}/data/nhl/det/games/stale-local-only.json" ]; then
    fail "replaces_stale: stale local-only file should be gone after restore"
  else
    pass
  fi
  cleanup "${repo}"; cleanup "${repo2}"; cleanup "${remote}"
}

test_restore_from_empty_remote_is_a_clean_noop() {
  local repo remote; remote="$(make_bare_remote)"
  local repo2; repo2="$(make_fake_repo)"
  mkdir -p "${repo2}/data/nhl"
  echo '{"already": "here"}' > "${repo2}/data/nhl/x.json"
  run_restore "${repo2}" "${remote}"
  assert_eq "empty_remote: restore exit 0 (not an error)" "0" "${EXIT}"
  assert_contains "empty_remote: explains nothing to restore" "${OUT}" "Nothing to restore yet"
  assert_file_exists "empty_remote: existing local data left alone" "${repo2}/data/nhl/x.json"
  cleanup "${repo2}"; cleanup "${remote}"
}

test_save_skips_on_failed_outcome() {
  local repo remote; repo="$(make_fake_repo)"; remote="$(make_bare_remote)"
  mkdir -p "${repo}/data/nhl"
  echo '{}' > "${repo}/data/nhl/x.json"
  echo '{"outcome": "failed"}' > "${repo}/data/last-refresh.json"
  run_save "${repo}" "${remote}"
  assert_eq "skip_on_failed: exit 0 (a deliberate no-op)" "0" "${EXIT}"
  assert_contains "skip_on_failed: explains why" "${OUT}" "outcome=\"failed\""

  # Confirm nothing was actually pushed: a restore from this remote
  # should still see "nothing to restore yet".
  local repo2; repo2="$(make_fake_repo)"
  run_restore "${repo2}" "${remote}"
  assert_contains "skip_on_failed: remote really is still empty" "${OUT}" "Nothing to restore yet"
  cleanup "${repo}"; cleanup "${repo2}"; cleanup "${remote}"
}

test_save_proceeds_on_ok_and_partial_and_missing_status() {
  local remote repo
  for outcome_case in ok partial missing; do
    remote="$(make_bare_remote)"
    repo="$(make_fake_repo)"
    mkdir -p "${repo}/data/nhl"
    echo '{}' > "${repo}/data/nhl/x.json"
    if [ "${outcome_case}" != "missing" ]; then
      echo "{\"outcome\": \"${outcome_case}\"}" > "${repo}/data/last-refresh.json"
    fi
    run_save "${repo}" "${remote}"
    assert_eq "proceeds_on_${outcome_case}: save exit 0" "0" "${EXIT}"
    assert_contains "proceeds_on_${outcome_case}: actually pushed" "${OUT}" "Pushing snapshot"
    cleanup "${repo}"; cleanup "${remote}"
  done
}

test_save_skip_outcome_check_override() {
  local repo remote; repo="$(make_fake_repo)"; remote="$(make_bare_remote)"
  mkdir -p "${repo}/data/nhl"
  echo '{}' > "${repo}/data/nhl/x.json"
  echo '{"outcome": "failed"}' > "${repo}/data/last-refresh.json"
  OUT="$(WINGDEX_STATE_REMOTE="file://${remote}" WINGDEX_STATE_SKIP_OUTCOME_CHECK=1 \
    "${repo}/scripts/state-save.sh" 2>&1)"
  EXIT=$?
  assert_eq "skip_override: exit 0" "0" "${EXIT}"
  assert_contains "skip_override: actually pushed despite failed outcome" "${OUT}" "Pushing snapshot"
  cleanup "${repo}"; cleanup "${remote}"
}

test_second_save_replaces_first_single_commit_no_history_growth() {
  local repo remote; repo="$(make_fake_repo)"; remote="$(make_bare_remote)"
  mkdir -p "${repo}/data/nhl"
  echo '{"v": 1}' > "${repo}/data/nhl/x.json"
  run_save "${repo}" "${remote}"
  assert_eq "replaces_first: first save exit 0" "0" "${EXIT}"

  echo '{"v": 2}' > "${repo}/data/nhl/x.json"
  echo '{}' > "${repo}/data/nhl/new-file.json"
  rm -f "${repo}/data/nhl/does-not-exist-anymore.json"  # no-op, just documents intent
  run_save "${repo}" "${remote}"
  assert_eq "replaces_first: second save exit 0" "0" "${EXIT}"

  local commit_count
  commit_count="$(git --git-dir="${remote}" log --oneline main 2>/dev/null | wc -l | tr -d ' ')"
  assert_eq "replaces_first: remote still has exactly one commit" "1" "${commit_count}"

  local repo2; repo2="$(make_fake_repo)"
  run_restore "${repo2}" "${remote}"
  assert_contains "replaces_first: restored content is the SECOND save's" \
    "$(cat "${repo2}/data/nhl/x.json")" '"v": 2'
  assert_file_exists "replaces_first: new file from second save present" "${repo2}/data/nhl/new-file.json"
  cleanup "${repo}"; cleanup "${repo2}"; cleanup "${remote}"
}

test_init_requires_remote_arg() {
  local repo; repo="$(make_fake_repo)"
  OUT="$("${repo}/scripts/state-init.sh" 2>&1)"; EXIT=$?
  assert_eq "init_requires_remote: exit 64" "64" "${EXIT}"
  cleanup "${repo}"
}

test_init_refuses_when_no_local_data() {
  local repo remote; repo="$(make_fake_repo)"; remote="$(make_bare_remote)"
  OUT="$("${repo}/scripts/state-init.sh" "file://${remote}" --yes 2>&1)"; EXIT=$?
  assert_eq "init_no_data: exit 1" "1" "${EXIT}"
  assert_contains "init_no_data: message" "${OUT}" "run the pipeline at least"
  cleanup "${repo}"; cleanup "${remote}"
}

test_init_yes_seeds_remote() {
  local repo remote; repo="$(make_fake_repo)"; remote="$(make_bare_remote)"
  mkdir -p "${repo}/data/nhl/det/games"
  echo '{"seed": true}' > "${repo}/data/nhl/det/games/1.json"
  OUT="$("${repo}/scripts/state-init.sh" "file://${remote}" --yes 2>&1)"; EXIT=$?
  assert_eq "init_yes: exit 0" "0" "${EXIT}"
  assert_contains "init_yes: reports seed complete" "${OUT}" "Seed complete"

  local repo2; repo2="$(make_fake_repo)"
  run_restore "${repo2}" "${remote}"
  assert_file_exists "init_yes: seeded file is restorable" "${repo2}/data/nhl/det/games/1.json"
  cleanup "${repo}"; cleanup "${repo2}"; cleanup "${remote}"
}

test_init_declining_prompt_pushes_nothing() {
  local repo remote; repo="$(make_fake_repo)"; remote="$(make_bare_remote)"
  mkdir -p "${repo}/data/nhl"
  echo '{}' > "${repo}/data/nhl/x.json"
  OUT="$(printf 'n\n' | "${repo}/scripts/state-init.sh" "file://${remote}" 2>&1)"; EXIT=$?
  assert_eq "init_decline: exit 0" "0" "${EXIT}"
  assert_contains "init_decline: reports aborted" "${OUT}" "Aborted"

  local repo2; repo2="$(make_fake_repo)"
  run_restore "${repo2}" "${remote}"
  assert_contains "init_decline: remote really is empty" "${OUT}" "Nothing to restore yet"
  cleanup "${repo}"; cleanup "${repo2}"; cleanup "${remote}"
}

# ---------------------------------------------------------------------------
# Run everything
# ---------------------------------------------------------------------------
for t in \
  test_save_requires_remote \
  test_restore_requires_remote \
  test_ssh_key_without_known_hosts_refused \
  test_save_then_restore_round_trips \
  test_restore_never_touches_schema_or_other_top_level_files \
  test_restore_replaces_stale_local_files_not_in_remote \
  test_restore_from_empty_remote_is_a_clean_noop \
  test_save_skips_on_failed_outcome \
  test_save_proceeds_on_ok_and_partial_and_missing_status \
  test_save_skip_outcome_check_override \
  test_second_save_replaces_first_single_commit_no_history_growth \
  test_init_requires_remote_arg \
  test_init_refuses_when_no_local_data \
  test_init_yes_seeds_remote \
  test_init_declining_prompt_pushes_nothing \
; do
  echo "--- ${t} ---"
  "${t}"
done

echo
echo "============================================================"
echo "state-{save,restore,init}.sh offline tests: ${PASS} passed, ${FAIL} failed"
if [ "${FAIL}" -gt 0 ]; then
  echo "Failed:${FAILED_NAMES}"
  exit 1
fi
exit 0
