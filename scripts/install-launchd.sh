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

if ! command -v uv >/dev/null 2>&1; then
  echo "ERROR: 'uv' not found on PATH -- needed to read config/refresh.json and check" >&2
  echo "config/contact.json before installing. Install it, or add its directory to PATH," >&2
  echo "then re-run this installer." >&2
  exit 1
fi

PIPELINE_DIR="${REPO_ROOT}/pipeline"
CONFIG_FILE="${REPO_ROOT}/config/refresh.json"

# ---------------------------------------------------------------------------
# User-Agent-contact task (2026-12-30): refuse to install a SCHEDULED job
# that would make real live calls while config/contact.json's
# user_agent_contact_url is still the placeholder -- an unattended nightly
# job is exactly the case where "nobody can tell who's hitting this API"
# matters most. A by-hand `scripts/refresh.sh` run still only WARNS (see
# that script) -- this installer is the one place that actually blocks.
# ---------------------------------------------------------------------------
contact_check_out="$(uv run --project "${PIPELINE_DIR}" python -m wingdex_pipeline.contact_config --check 2>&1)" \
  || contact_check_rc=$?
contact_check_rc="${contact_check_rc:-0}"
if [ "${contact_check_rc}" -eq 1 ] && [ "${contact_check_out}" = "placeholder" ]; then
  echo "ERROR: refusing to install the scheduled job -- config/contact.json's" >&2
  echo "user_agent_contact_url is still the placeholder. An unattended nightly job making" >&2
  echo "real live calls needs a real, resolving contact URL (no personal name or email)," >&2
  echo "per this project's API-politeness rule. Edit that file, then re-run this installer." >&2
  exit 1
elif [ "${contact_check_rc}" -ne 0 ]; then
  echo "ERROR: could not check config/contact.json (${contact_check_out}). Fix that file, then" >&2
  echo "re-run this installer." >&2
  exit 1
fi

# ---------------------------------------------------------------------------
# Scheduled times (game-gated-refresh task, 2026-12-30): config/refresh.json's
# scheduled_times, defaulting to the single 04:30 slot -- see that file's own
# _comment_scheduled_times and docs/OPERATIONS.md "Game-gated refresh" for why
# an extra slot is harmless rather than wasted on a no-game night.
# ---------------------------------------------------------------------------
refresh_config_shell="$(uv run --project "${PIPELINE_DIR}" python -m wingdex_pipeline.refresh_config "${CONFIG_FILE}" --shell)" \
  || { echo "ERROR: could not read ${CONFIG_FILE} (invalid config) -- fix it, then re-run this installer." >&2; exit 1; }
# shellcheck disable=SC1090
eval "${refresh_config_shell}"

build_start_calendar_interval_xml() {
  local -a times=($1)
  local n="${#times[@]}" hour minute t
  if [ "${n}" -eq 1 ]; then
    t="${times[0]}"
    hour=$((10#${t%%:*})); minute=$((10#${t##*:}))
    printf '  <dict>\n    <key>Hour</key>\n    <integer>%d</integer>\n    <key>Minute</key>\n    <integer>%d</integer>\n  </dict>\n' \
      "${hour}" "${minute}"
  else
    printf '  <array>\n'
    for t in "${times[@]}"; do
      hour=$((10#${t%%:*})); minute=$((10#${t##*:}))
      printf '    <dict>\n      <key>Hour</key>\n      <integer>%d</integer>\n      <key>Minute</key>\n      <integer>%d</integer>\n    </dict>\n' \
        "${hour}" "${minute}"
    done
    printf '  </array>\n'
  fi
}

START_CALENDAR_INTERVAL_XML_FILE="$(mktemp "${TMPDIR:-/tmp}/wingdex-launchd-sci.XXXXXX")"
build_start_calendar_interval_xml "${REFRESH_SCHEDULED_TIMES}" > "${START_CALENDAR_INTERVAL_XML_FILE}"

echo "This will:"
echo "  1. Create ${LOG_DIR} (if missing)."
echo "  2. Write ${TARGET_PLIST}, a macOS LaunchAgent that runs:"
echo "       ${REFRESH_SCRIPT}"
echo "     with working directory ${REPO_ROOT}, at: ${REFRESH_SCHEDULED_TIMES} local time"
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
tmp_plist_2="$(mktemp "${TMPDIR:-/tmp}/wingdex-launchd-plist2.XXXXXX")"
sed \
  -e "s|__REFRESH_SCRIPT_PATH__|${REFRESH_SCRIPT}|g" \
  -e "s|__WORKING_DIRECTORY__|${REPO_ROOT}|g" \
  -e "s|__STDOUT_LOG_PATH__|${STDOUT_LOG}|g" \
  -e "s|__STDERR_LOG_PATH__|${STDERR_LOG}|g" \
  "${TEMPLATE}" > "${tmp_plist}"
# The StartCalendarInterval block is multi-line XML, not a scalar value --
# substituted via sed's own r(ead file)/d(elete marker line) idiom instead
# of a plain s|from|to|, which can't hold embedded newlines portably across
# GNU and BSD sed (macOS ships BSD sed).
sed -e "/__START_CALENDAR_INTERVAL_XML__/{r ${START_CALENDAR_INTERVAL_XML_FILE}
d
}" "${tmp_plist}" > "${tmp_plist_2}"
rm -f "${tmp_plist}" "${START_CALENDAR_INTERVAL_XML_FILE}"
mv "${tmp_plist_2}" "${TARGET_PLIST}"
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
