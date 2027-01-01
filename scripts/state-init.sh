#!/usr/bin/env bash
# Run ONCE, by hand, to seed the private companion state repo from
# whatever's already in this machine's local data/nhl/ and data/pwhl/.
# After this, the nightly GitHub Actions job (or any other scheduled
# refresh.sh run) restores from and saves back to the same remote via
# state-restore.sh/state-save.sh -- this script is not part of that
# cycle, just the one-time bootstrap. See docs/OPERATIONS.md "State
# design: the private companion repo".
#
# Usage:
#   scripts/state-init.sh <remote-url> [--branch main] [--yes]
#
# <remote-url> is whatever you'll also put in the GitHub Actions secret /
# the WINGDEX_STATE_REMOTE env var for state-save.sh/state-restore.sh --
# typically git@github.com:<you>/wingdex-data.git for the real private
# repo, or a file:///path/to/bare.git path for local testing.
#
# Prints exactly what it's about to push (which directories, their real
# sizes) and asks for y/N confirmation before doing anything, unless
# --yes is passed (for a non-interactive first-seed, e.g. from another
# script -- never used by the nightly job itself, which always restores/
# saves, never re-inits).
#
# Delegates the actual push to state-save.sh (same single-orphan-commit,
# force-pushed scheme used every night after this) -- so if the target
# branch already has a commit (a re-run of this script, or a remote that
# wasn't actually empty), this REPLACES it, same as every nightly save
# does. The confirmation prompt above is this script's own safety net for
# that, not a different push strategy.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
DATA_DIR="${REPO_ROOT}/data"

log() { printf '%s [state-init] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
log_err() { printf '%s [state-init] ERROR: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }

usage() {
  cat <<'EOF'
usage: scripts/state-init.sh <remote-url> [--branch <name>] [--yes]

One-time, by-hand seed of the private companion state repo from this
machine's local data/nhl/ and data/pwhl/. See this file's own header
comment and docs/OPERATIONS.md for the full explanation.
EOF
}

REMOTE=""
BRANCH="main"
ASSUME_YES=0

while [ $# -gt 0 ]; do
  case "$1" in
    --branch)
      [ $# -ge 2 ] || { echo "ERROR: --branch requires a value" >&2; usage >&2; exit 64; }
      BRANCH="$2"; shift 2 ;;
    --yes) ASSUME_YES=1; shift ;;
    --help|-h) usage; exit 0 ;;
    -*)
      echo "ERROR: unknown flag: $1" >&2; usage >&2; exit 64 ;;
    *)
      if [ -n "${REMOTE}" ]; then
        echo "ERROR: unexpected extra argument: $1" >&2; usage >&2; exit 64
      fi
      REMOTE="$1"; shift ;;
  esac
done

if [ -z "${REMOTE}" ]; then
  log_err "A remote URL is required."
  usage >&2
  exit 64
fi

if [ ! -d "${DATA_DIR}/nhl" ] && [ ! -d "${DATA_DIR}/pwhl" ]; then
  log_err "Neither data/nhl/ nor data/pwhl/ exists locally -- run the pipeline at least " \
    "once (uv run wingdex-pipeline run --source live, or --source fixtures to try this " \
    "script risk-free) before seeding state from it."
  exit 1
fi

echo "This will push ONE commit to:"
echo "  remote: ${REMOTE}"
echo "  branch: ${BRANCH}"
echo "containing, from this machine's current data/ directory:"
for league in nhl pwhl; do
  if [ -d "${DATA_DIR}/${league}" ]; then
    size="$(du -sh "${DATA_DIR}/${league}" 2>/dev/null | cut -f1)"
    count="$(find "${DATA_DIR}/${league}" -type f | wc -l | tr -d ' ')"
    echo "  - data/${league}/  (${size}, ${count} files)"
  else
    echo "  - data/${league}/  (none locally -- not included)"
  fi
done
echo
echo "This does NOT touch the public repo, data/schema/, or any GitHub setting."
echo

if [ "${ASSUME_YES}" -ne 1 ]; then
  printf 'Proceed? [y/N] '
  read -r answer
  case "${answer}" in
    y|Y|yes|YES) ;;
    *) log "Aborted -- nothing pushed."; exit 0 ;;
  esac
fi

export WINGDEX_STATE_REMOTE="${REMOTE}"
export WINGDEX_STATE_BRANCH="${BRANCH}"
export WINGDEX_STATE_SKIP_OUTCOME_CHECK=1
"${SCRIPT_DIR}/state-save.sh"
log "Seed complete. Future runs use state-restore.sh/state-save.sh against the same remote/branch."
