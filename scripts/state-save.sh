#!/usr/bin/env bash
# Saves pipeline state (data/nhl/ and data/pwhl/) to the private companion
# state repo, as a single orphan commit that REPLACES whatever was there
# before (force-pushed) -- see docs/OPERATIONS.md "State design: the
# private companion repo" for the full reasoning. The short version: this
# repo's only job is "what does the pipeline need to resume incrementally
# tomorrow night," nobody ever audits its past commits (every fetch
# already carries its own source_endpoint/fetched_at/raw_response_hash
# provenance INSIDE each JSON file -- see docs/ROADMAP.md "Provenance"),
# so keeping history at all would only cost disk for no benefit: every
# save() would otherwise add a few MB of new blobs forever. One commit,
# always replaced, means this repo's size stays close to data/{nhl,pwhl}/'s
# own live size indefinitely, never compounding.
#
# Required env:
#   WINGDEX_STATE_REMOTE       git remote URL (see state-restore.sh)
# Optional env:
#   WINGDEX_STATE_BRANCH       default "main"
#   WINGDEX_STATE_SSH_KEY_PATH see state-restore.sh
#   WINGDEX_STATE_KNOWN_HOSTS  see state-restore.sh (required together with
#                               WINGDEX_STATE_SSH_KEY_PATH)
#   WINGDEX_STATE_SKIP_OUTCOME_CHECK
#                               if "1", save even when data/last-refresh.json
#                               says outcome=failed, or doesn't exist at all
#                               beyond the normal "missing status file ->
#                               proceed" default (see below). Set by
#                               state-init.sh, which runs before any
#                               refresh.sh run may have ever happened.
#
# Refuses to save (exit 0, not an error -- a deliberate no-op) when
# data/last-refresh.json's own "outcome" is "failed", unless the skip flag
# above is set: never persist state from a run that is known to have
# produced bad or incomplete output. A MISSING status file is treated as
# "proceed" by default (not as a failure) -- that is the normal state
# before the very first refresh.sh run.
#
# Exit codes: 0 success or a deliberate no-op (outcome=failed, or nothing
# under data/nhl or data/pwhl exists yet); 2 usage/config error; 1 a real
# git failure.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PIPELINE_DIR="${REPO_ROOT}/pipeline"
DATA_DIR="${REPO_ROOT}/data"
STATUS_FILE="${DATA_DIR}/last-refresh.json"

log() { printf '%s [state-save] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
log_err() { printf '%s [state-save] ERROR: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }

if [ -z "${WINGDEX_STATE_REMOTE:-}" ]; then
  log_err "WINGDEX_STATE_REMOTE is required (a git remote URL for the private state repo)."
  exit 2
fi
STATE_BRANCH="${WINGDEX_STATE_BRANCH:-main}"
SKIP_OUTCOME_CHECK="${WINGDEX_STATE_SKIP_OUTCOME_CHECK:-0}"

if [ -n "${WINGDEX_STATE_SSH_KEY_PATH:-}" ]; then
  if [ -z "${WINGDEX_STATE_KNOWN_HOSTS:-}" ]; then
    log_err "WINGDEX_STATE_SSH_KEY_PATH is set but WINGDEX_STATE_KNOWN_HOSTS is not."
    log_err "Refusing to use an SSH remote without a pinned known_hosts file."
    exit 2
  fi
  export GIT_SSH_COMMAND="ssh -i ${WINGDEX_STATE_SSH_KEY_PATH} -o UserKnownHostsFile=${WINGDEX_STATE_KNOWN_HOSTS} -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes -o BatchMode=yes"
fi

if [ "${SKIP_OUTCOME_CHECK}" != "1" ] && [ -f "${STATUS_FILE}" ]; then
  outcome="$(uv run --project "${PIPELINE_DIR}" python -c '
import json, sys
try:
    with open(sys.argv[1]) as f:
        doc = json.load(f)
    print(doc.get("outcome") or "")
except Exception:
    print("")
' "${STATUS_FILE}" 2>/dev/null || true)"
  if [ "${outcome}" = "failed" ]; then
    log "Skipping save: ${STATUS_FILE} reports outcome=\"failed\" -- never persisting a known-bad run's output. (Set WINGDEX_STATE_SKIP_OUTCOME_CHECK=1 to override.)"
    exit 0
  fi
fi

if [ ! -d "${DATA_DIR}/nhl" ] && [ ! -d "${DATA_DIR}/pwhl" ]; then
  log "Nothing under data/nhl/ or data/pwhl/ to save -- skipping."
  exit 0
fi

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/wingdex-state-save.XXXXXX")"
cleanup() { rm -rf "${WORK_DIR}"; }
trap cleanup EXIT

git init --quiet "${WORK_DIR}"
for league in nhl pwhl; do
  if [ -d "${DATA_DIR}/${league}" ]; then
    cp -a "${DATA_DIR}/${league}" "${WORK_DIR}/${league}"
  fi
done
( cd "${WORK_DIR}" && git add -A )
if ( cd "${WORK_DIR}" && git diff --cached --quiet ); then
  log "Nothing to commit (data/nhl/ and data/pwhl/ are both empty or absent) -- skipping."
  exit 0
fi

(
  cd "${WORK_DIR}"
  git -c user.name="wingdex-refresh" -c user.email="wingdex-refresh@localhost" \
    commit --quiet -m "wingdex state snapshot $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  git branch -M "${STATE_BRANCH}"
)

size_report="$(du -sh "${WORK_DIR}" 2>/dev/null | cut -f1)"
log "Pushing snapshot (${size_report}) to ${WINGDEX_STATE_REMOTE} (branch ${STATE_BRANCH}, force -- this repo keeps no history by design)..."
( cd "${WORK_DIR}" && git push --quiet --force "${WINGDEX_STATE_REMOTE}" "HEAD:${STATE_BRANCH}" )
log "Done."
