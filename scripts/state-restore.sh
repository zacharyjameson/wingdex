#!/usr/bin/env bash
# Restores pipeline state (data/nhl/ and data/pwhl/ -- the gitignored,
# incrementally-built output `wingdex-pipeline run` needs to resume
# without re-fetching everything) from the private companion state repo,
# into this checkout's data/ directory.
#
# See docs/OPERATIONS.md "State design: the private companion repo" for
# the full design (what persists, what's rebuilt every run, the
# single-orphan-commit-per-save scheme, and the real size/growth numbers
# this was sized against). In one sentence: the private repo holds EXACTLY
# one commit at a time (state-save.sh force-pushes a fresh orphan commit
# over the last one every time -- there is no history to restore FROM,
# only ever "the current snapshot"), so this script's whole job is a
# depth-1 clone followed by replacing data/nhl/ and data/pwhl/ wholesale
# with what that commit holds for each league.
#
# Deliberately never touches anything else under data/ -- data/schema/
# (the pipeline/site contract) and data/{league_capabilities,labels}.json
# (republished verbatim from config/ every run) belong to the PUBLIC repo
# checkout, not this private one, and data/last-refresh.json is this
# run's own operational status, never persisted across runs at all.
#
# Required env:
#   WINGDEX_STATE_REMOTE       git remote URL (git@github.com:... or
#                               file:///path/to/bare.git for local/offline
#                               testing -- see scripts/tests/test_state.sh)
# Optional env:
#   WINGDEX_STATE_BRANCH       default "main"
#   WINGDEX_STATE_SSH_KEY_PATH path to a private key file (mode 600) --
#                               only meaningful for an ssh:// or
#                               git@host:... remote; omit entirely for a
#                               file:// remote (plain git, no SSH at all)
#   WINGDEX_STATE_KNOWN_HOSTS  path to a known_hosts file pinning the
#                               remote host's key -- REQUIRED whenever
#                               WINGDEX_STATE_SSH_KEY_PATH is set (fails
#                               closed otherwise: an SSH remote with no
#                               pinned host key is exactly the
#                               ssh-keyscan-at-runtime TOFU risk this
#                               design explicitly avoids)
#
# Exit codes: 0 success (including "remote has no state yet -- nothing to
# restore, a brand-new companion repo before state-init.sh has ever run");
# 2 usage/config error (missing WINGDEX_STATE_REMOTE, or an SSH remote
# with no known_hosts); 1 a real git failure (bad credentials, network).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
DATA_DIR="${REPO_ROOT}/data"

log() { printf '%s [state-restore] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
log_err() { printf '%s [state-restore] ERROR: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }

if [ -z "${WINGDEX_STATE_REMOTE:-}" ]; then
  log_err "WINGDEX_STATE_REMOTE is required (a git remote URL for the private state repo)."
  exit 2
fi
STATE_BRANCH="${WINGDEX_STATE_BRANCH:-main}"

if [ -n "${WINGDEX_STATE_SSH_KEY_PATH:-}" ]; then
  if [ -z "${WINGDEX_STATE_KNOWN_HOSTS:-}" ]; then
    log_err "WINGDEX_STATE_SSH_KEY_PATH is set but WINGDEX_STATE_KNOWN_HOSTS is not."
    log_err "Refusing to use an SSH remote without a pinned known_hosts file -- that is" \
      "exactly the ssh-keyscan-at-runtime trust-on-first-use risk this design avoids."
    exit 2
  fi
  export GIT_SSH_COMMAND="ssh -i ${WINGDEX_STATE_SSH_KEY_PATH} -o UserKnownHostsFile=${WINGDEX_STATE_KNOWN_HOSTS} -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes -o BatchMode=yes"
fi

CLONE_DIR="$(mktemp -d "${TMPDIR:-/tmp}/wingdex-state-restore.XXXXXX")"
cleanup() { rm -rf "${CLONE_DIR}"; }
trap cleanup EXIT

CLONE_ERR_FILE="$(mktemp "${TMPDIR:-/tmp}/wingdex-state-restore-clone-err.XXXXXX")"
log "Fetching ${WINGDEX_STATE_REMOTE} (branch ${STATE_BRANCH}, depth 1)..."
if ! git clone --quiet --depth 1 --branch "${STATE_BRANCH}" --single-branch \
    "${WINGDEX_STATE_REMOTE}" "${CLONE_DIR}" 2>"${CLONE_ERR_FILE}"; then
  # A brand-new private repo with no commits yet (state-init.sh hasn't
  # run) legitimately has no such branch -- that is not a failure, it is
  # "there is nothing to restore yet." Anything else (bad auth, host
  # unreachable, wrong URL) is a real failure and must fail closed.
  err_text="$(cat "${CLONE_ERR_FILE}" 2>/dev/null || true)"
  rm -f "${CLONE_ERR_FILE}"
  if printf '%s' "${err_text}" | grep -qiE "Remote branch ${STATE_BRANCH} not found|couldn't find remote ref|repository '.*' not found|does not appear to be a git repository"; then
    log "Nothing to restore yet (no '${STATE_BRANCH}' branch at the remote, or the remote repo " \
      "itself is empty) -- this is expected before state-init.sh has ever run. Continuing with " \
      "whatever is already on disk."
    exit 0
  fi
  log_err "git clone failed:"
  printf '%s\n' "${err_text}" >&2
  exit 1
fi
rm -f "${CLONE_ERR_FILE}"

mkdir -p "${DATA_DIR}"
restored_any=0
for league in nhl pwhl; do
  if [ -d "${CLONE_DIR}/${league}" ]; then
    rm -rf "${DATA_DIR:?}/${league}"
    cp -a "${CLONE_DIR}/${league}" "${DATA_DIR}/${league}"
    log "Restored data/${league}/ ($(du -sh "${DATA_DIR}/${league}" 2>/dev/null | cut -f1))."
    restored_any=1
  else
    log "Remote has no ${league}/ -- leaving data/${league}/ as-is (either not tracked yet, or this league isn't in the snapshot)."
  fi
done

if [ "${restored_any}" -eq 0 ]; then
  log "Remote snapshot was empty for both leagues -- nothing restored."
fi

log "Done."
