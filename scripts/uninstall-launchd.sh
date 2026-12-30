#!/usr/bin/env bash
# Removes the wingdex nightly refresh LaunchAgent installed by
# scripts/install-launchd.sh: unloads it via `launchctl bootout` (the
# modern replacement for `launchctl unload`) and deletes the plist from
# ~/Library/LaunchAgents/. Prints exactly what it's about to do and asks
# for explicit y/N confirmation first.
#
# Never run automatically by any other tool in this repo -- the owner runs
# it by hand. See docs/OPERATIONS.md "Scheduling".
set -euo pipefail

LABEL="com.wingdex.refresh"
TARGET_PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"

if [ "$(uname)" != "Darwin" ]; then
  echo "ERROR: launchd is macOS-only; there is nothing to uninstall here." >&2
  exit 1
fi

uid="$(id -u)"
if [ "${uid}" -eq 0 ]; then
  echo "ERROR: refusing to run as root." >&2
  exit 1
fi

if [ ! -f "${TARGET_PLIST}" ]; then
  echo "No LaunchAgent installed at ${TARGET_PLIST} -- nothing to do."
  exit 0
fi

echo "This will:"
echo "  1. Run: launchctl bootout gui/${uid} ${TARGET_PLIST}"
echo "  2. Delete ${TARGET_PLIST}"
echo "  (logs/ and data/ are left untouched -- this only removes the schedule.)"
echo
printf "Proceed? [y/N] "
read -r reply
case "${reply}" in
  y|Y|yes|Yes|YES) ;;
  *) echo "Aborted -- nothing was changed."; exit 0 ;;
esac

if launchctl bootout "gui/${uid}" "${TARGET_PLIST}"; then
  echo "Unloaded ${LABEL} via launchctl bootout."
else
  echo "WARNING: 'launchctl bootout' failed or the job wasn't loaded -- continuing to remove the plist file." >&2
fi

rm -f "${TARGET_PLIST}"
echo "Removed ${TARGET_PLIST}."
