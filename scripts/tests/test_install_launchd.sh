#!/usr/bin/env bash
# Narrowly-scoped offline tests for scripts/install-launchd.sh.
#
# Deliberately does NOT exercise this script end-to-end: doing so would
# mean either touching the real ~/Library/LaunchAgents or running
# `launchctl` for real, both explicitly out of scope (see this repo's own
# standing rule and the task that added these tests). What IS tested here:
#
# 1. The contact-placeholder refusal (User-Agent-contact task, 2026-12-30)
#    -- run the REAL script as committed. config/contact.json's
#    user_agent_contact_url is confirmed still the placeholder as of this
#    writing, so the real script is expected to refuse and exit 1 BEFORE
#    the y/N confirmation prompt, and therefore before it ever touches
#    ~/Library or calls `launchctl` -- safe to run for real, not a stub.
# 2. build_start_calendar_interval_xml's pure XML-generation logic
#    (game-gated-refresh task, 2026-12-30), extracted from the real file
#    via awk (so a future edit to the function is tested as it actually
#    is, not a hand-copied duplicate) and sourced into a subshell --
#    no filesystem side effects of its own either way.
#
# Run with: bash scripts/tests/test_install_launchd.sh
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

test_refuses_while_contact_is_a_placeholder() {
  # Answers "N" on stdin so that IF the refusal somehow didn't fire (a
  # regression), the script would still abort at the confirmation prompt
  # rather than proceed to ~/Library -- a deliberate belt-and-suspenders
  # safety net for this one test, not a statement that the prompt path
  # itself is what's under test here.
  local out rc=0
  out="$(printf 'N\n' | "${REPO_ROOT}/scripts/install-launchd.sh" 2>&1)" || rc=$?
  assert_eq "placeholder_refusal: exit code is 1" "1" "${rc}"
  assert_contains "placeholder_refusal: message" "${out}" "still the placeholder"
  assert_contains "placeholder_refusal: never reaches the confirmation prompt" "${out}" "still the placeholder"
  case "${out}" in
    *"Proceed?"*) fail "placeholder_refusal: must exit before the y/N prompt, but the prompt text appeared" ;;
    *) pass ;;
  esac
}

test_start_calendar_interval_xml_single_time() {
  local extracted out
  extracted="$(awk '/^build_start_calendar_interval_xml\(\) \{/,/^}/' "${REPO_ROOT}/scripts/install-launchd.sh")"
  out="$(bash -c "${extracted}
build_start_calendar_interval_xml '04:30'")"
  assert_contains "sci_single: uses a <dict>, not an <array>" "${out}" "<dict>"
  case "${out}" in
    *"<array>"*) fail "sci_single: a single time must not produce an <array>" ;;
    *) pass ;;
  esac
  assert_contains "sci_single: Hour 4" "${out}" "<integer>4</integer>"
  assert_contains "sci_single: Minute 30" "${out}" "<integer>30</integer>"
}

test_start_calendar_interval_xml_multiple_times() {
  local extracted out
  extracted="$(awk '/^build_start_calendar_interval_xml\(\) \{/,/^}/' "${REPO_ROOT}/scripts/install-launchd.sh")"
  out="$(bash -c "${extracted}
build_start_calendar_interval_xml '04:30 23:30'")"
  assert_contains "sci_multi: uses an <array>" "${out}" "<array>"
  assert_contains "sci_multi: first entry Hour 4" "${out}" "<integer>4</integer>"
  assert_contains "sci_multi: second entry Hour 23" "${out}" "<integer>23</integer>"
}

test_start_calendar_interval_xml_leading_zero_is_base_ten() {
  # A real bash gotcha this function must avoid: $((08)) is an arithmetic
  # syntax error (08/09 aren't valid octal digits) unless forced to base
  # 10 via 10#... -- "08:09" is a perfectly plausible scheduled time.
  local extracted out rc=0
  extracted="$(awk '/^build_start_calendar_interval_xml\(\) \{/,/^}/' "${REPO_ROOT}/scripts/install-launchd.sh")"
  out="$(bash -c "${extracted}
build_start_calendar_interval_xml '08:09'" 2>&1)" || rc=$?
  assert_eq "sci_leading_zero: exits 0 (no arithmetic error)" "0" "${rc}"
  assert_contains "sci_leading_zero: Hour 8" "${out}" "<integer>8</integer>"
  assert_contains "sci_leading_zero: Minute 9" "${out}" "<integer>9</integer>"
}

for t in \
  test_refuses_while_contact_is_a_placeholder \
  test_start_calendar_interval_xml_single_time \
  test_start_calendar_interval_xml_multiple_times \
  test_start_calendar_interval_xml_leading_zero_is_base_ten \
; do
  echo "--- ${t} ---"
  "${t}"
done

echo
echo "============================================================"
echo "install-launchd.sh offline tests: ${PASS} passed, ${FAIL} failed"
if [ "${FAIL}" -gt 0 ]; then
  echo "Failed:${FAILED_NAMES}"
  exit 1
fi
exit 0
