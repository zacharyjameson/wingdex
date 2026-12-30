#!/usr/bin/env bash
# Installs the wingdex nightly refresh as a macOS LaunchAgent, from the
# template at scripts/launchd/com.wingdex.refresh.plist.template. Prints
# exactly what it is about to do, asks for explicit y/N confirmation, then
# writes ~/Library/LaunchAgents/com.wingdex.refresh.plist and loads it with
# `launchctl bootstrap` (the modern replacement for `launchctl load`).
#
# This script is never run automatically by any other tool in this repo --
# the owner runs it by hand when he wants the scheduled job installed. See
# docs/OPERATIONS.md "Scheduling" for the full guide, including what
# launchd does and does not guarantee.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
TEMPLATE="${SCRIPT_DIR}/launchd/com.wingdex.refresh.plist.template"
LABEL="com.wingdex.refresh"
TARGET_DIR="${HOME}/Library/LaunchAgents"
TARGET_PLIST="${TARGET_DIR}/${LABEL}.plist"
REFRESH_SCRIPT="${SCRIPT_DIR}/refresh.sh"
LOG_DIR="${REPO_ROOT}/logs"
STDOUT_LOG="${LOG_DIR}/launchd-stdout.log"
STDERR_LOG="${LOG_DIR}/launchd-stderr.log"

if [ "$(uname)" != "Darwin" ]; then
  echo "ERROR: launchd is macOS-only. See docs/OPERATIONS.md for the cron/systemd examples on Linux." >&2
  exit 1
fi

uid="$(id -u)"
if [ "${uid}" -eq 0 ]; then
  echo "ERROR: refusing to run as root. Run this as the user account that should own the LaunchAgent." >&2
  exit 1
fi

if [ ! -f "${TEMPLATE}" ]; then
  echo "ERROR: template not found at ${TEMPLATE}" >&2
  exit 1
fi

echo "This will:"
echo "  1. Create ${LOG_DIR} (if missing)."
echo "  2. Write ${TARGET_PLIST}, a macOS LaunchAgent that runs:"
echo "       ${REFRESH_SCRIPT}"
echo "     with working directory ${REPO_ROOT}, every day at 04:30 local time"
echo "     (RunAtLoad: false -- it will NOT run immediately on install)."
echo "  3. launchd's own stdout/stderr for each run go to:"
echo "       ${STDOUT_LOG}"
echo "       ${STDERR_LOG}"
echo "     (refresh.sh additionally keeps its own dated log under ${LOG_DIR}/refresh-YYYYMMDD.log)"
echo "  4. Run: launchctl bootstrap gui/${uid} ${TARGET_PLIST}"
echo
if [ -f "${TARGET_PLIST}" ]; then
  echo "NOTE: ${TARGET_PLIST} already exists and will be overwritten."
fi
echo "launchd runs a missed job after this Mac wakes from sleep; it does NOT wake a sleeping Mac"
echo "to run one on time. See docs/OPERATIONS.md 'Scheduling' for details."
echo
printf "Proceed? [y/N] "
read -r reply
case "${reply}" in
  y|Y|yes|Yes|YES) ;;
  *) echo "Aborted -- nothing was changed."; exit 0 ;;
esac

mkdir -p "${LOG_DIR}"
mkdir -p "${TARGET_DIR}"

tmp_plist="$(mktemp "${TMPDIR:-/tmp}/wingdex-launchd-plist.XXXXXX")"
sed \
  -e "s|__REFRESH_SCRIPT_PATH__|${REFRESH_SCRIPT}|g" \
  -e "s|__WORKING_DIRECTORY__|${REPO_ROOT}|g" \
  -e "s|__STDOUT_LOG_PATH__|${STDOUT_LOG}|g" \
  -e "s|__STDERR_LOG_PATH__|${STDERR_LOG}|g" \
  "${TEMPLATE}" > "${tmp_plist}"
mv "${tmp_plist}" "${TARGET_PLIST}"
echo "Wrote ${TARGET_PLIST}."

# `launchctl bootout` first (ignored if not currently loaded) so a re-run of
# this installer after an edit cleanly replaces the running job instead of
# `bootstrap` failing because the label is already loaded.
launchctl bootout "gui/${uid}" "${TARGET_PLIST}" >/dev/null 2>&1 || true

if launchctl bootstrap "gui/${uid}" "${TARGET_PLIST}"; then
  echo "Installed and loaded ${LABEL} via launchctl bootstrap."
  echo "Check status any time with: launchctl print gui/${uid}/${LABEL}"
else
  echo "ERROR: 'launchctl bootstrap gui/${uid} ${TARGET_PLIST}' failed." >&2
  echo "The plist was written to ${TARGET_PLIST} but is NOT loaded." >&2
  echo "Common causes: a stale copy already loaded under a different path (try" >&2
  echo "scripts/uninstall-launchd.sh first), or a malformed plist (run 'plutil -lint" >&2
  echo "${TARGET_PLIST}' to check)." >&2
  exit 1
fi
