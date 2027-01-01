# Launching on GitHub Pages

This is the owner's setup guide for going live: a public repo, a
scheduled GitHub Actions job (`.github/workflows/nightly.yml`), and a
private companion repo holding pipeline state between runs. See
`docs/OPERATIONS.md` for how `scripts/refresh.sh` itself works (this
workflow is a thin wrapper around it) and "State design: the private
companion repo" there for what the companion repo holds and why.

## Decisions already made (not re-litigated here)

- The site is public, on GitHub Pages, from the owner's own personal
  public GitHub repo -- URL `https://<owner>.github.io/<repo>/`.
- The nightly refresh runs on GitHub Actions (`schedule` + manual
  `workflow_dispatch`).
- Pipeline state (`data/nhl/`, `data/pwhl/`) lives in a small, **private**
  companion repo, restored/saved by the workflow around each run -- not a
  `data` branch of the public repo (that earlier plan is superseded; see
  `docs/ROADMAP.md`'s "Provenance and pipeline state").

## CI design

### Triggers and guard

- `schedule`: one cron, `37 8 * * *` (UTC). 04:30 US/Eastern is 09:30 UTC
  in EST (UTC-5, roughly early November to mid-March) or 08:30 UTC in EDT
  (UTC-4, the rest of the year) -- cron can't express "local time," so
  this picks 08:37 UTC, which lands at 04:37 EDT or 03:37 EST either way:
  always inside the intended pre-dawn Eastern window, never off by a
  full hour the way a naive "30 9" pick would be for half the year. The
  minute (37) is deliberately non-round, since GitHub's own docs warn a
  scheduled run can be delayed under load, and round minutes see the
  most contention.
- `workflow_dispatch`: manual, with two inputs -- `mode` (`canary` |
  `normal` | `catch-up`) and `deploy` (boolean, default true).
- **Schedule kill switch:** the `refresh` job's own `if:` requires the
  *repository variable* `vars.NIGHTLY_ENABLED == 'true'` whenever the
  trigger is `schedule` (a manual dispatch always runs regardless). This
  is a plain on/off switch, not a secret -- its only purpose is making
  sure merging this workflow file, or any future edit to it, can never
  by itself start spending live-call budget on a schedule. It starts
  unset (falsy), so the very first real nightly run only happens once
  the owner deliberately sets it.
- No `pull_request`, `pull_request_target`, `issue_comment`, `push`, or
  any other externally-triggerable event. Nobody outside this repo's own
  write access can cause this workflow to run at all.

### Permissions, concurrency, pinning

- Top-level `permissions: contents: read` only. The `refresh` job
  inherits that with no override. Only the `deploy` job (a separate job,
  `needs: refresh`) gets `pages: write` + `id-token: write` -- the
  minimum GitHub's own Pages-via-Actions deploy action requires, and
  nothing else in this workflow ever touches the Pages API.
- `concurrency: { group: wingdex-nightly, cancel-in-progress: false }` --
  a run already in flight is never cancelled by a newer trigger (a
  mid-flight cancellation could leave the private companion repo's state
  or the live site in an inconsistent place); a second trigger simply
  queues.
- Every `uses:` is pinned to a full 40-character commit SHA, with the
  version tag it currently resolves to in a trailing comment --
  `pipeline/tests/test_nightly_workflow_lint.py` asserts this for real
  (parses the YAML, checks every ref against `^[0-9a-f]{40}$`). Resolved
  by hand via `git ls-remote --tags --refs https://github.com/<repo>.git`
  against each action's real upstream repo (never guessed, never taken
  from a cached memory of a version number) --
  `actions/checkout@v6`, `astral-sh/setup-uv@v7`, `actions/setup-node@v7`,
  `actions/upload-pages-artifact@v4`, `actions/deploy-pages@v4`. Only
  `actions/*` and `astral-sh/setup-uv` are used -- no other third-party
  action. `actions/configure-pages` was deliberately **not** added: the
  only confirmed-official recipe for it (GitHub's own Pages-via-custom-
  workflow docs, checked for this task) doesn't state it's strictly
  required alongside `upload-pages-artifact`/`deploy-pages`, and it needs
  `pages: write` itself -- adding it would mean granting the `refresh`
  job that permission too, contradicting the "only the deploy job gets
  elevated permissions" split above for a benefit that isn't confirmed
  necessary. Revisit if a real Pages deploy ever needs it.
- To re-pin an action to a newer release later: run the same
  `git ls-remote --tags --refs` command, pick the SHA for the new tag,
  update both the SHA and the `# vN` comment on that line, then re-run
  `uv run pytest pipeline/tests/test_nightly_workflow_lint.py` to
  confirm the new line still passes every check. `.github/dependabot.yml`
  (github-actions ecosystem, weekly) opens a PR for this automatically
  going forward -- it bumps the pinned SHA and the version it represents,
  never an unpinned tag.

### Jobs

**`refresh`** (the only job that makes live calls or touches the private
repo):

1. Check out the public repo (`persist-credentials: false` -- this job
   never pushes anything back to the public repo itself).
2. Set up `uv` and Node; `uv sync --extra dev` in `pipeline/`, `npm ci`
   in `site/`.
3. **Preflight:** fail the job immediately (before any live call) if
   either required secret (`WINGDEX_STATE_REMOTE`,
   `WINGDEX_STATE_DEPLOY_KEY`) is empty, or if
   `wingdex_pipeline.contact_config --check` doesn't report `real` (i.e.
   `config/contact.json`'s `user_agent_contact_url` is still the
   placeholder, or that file is missing/invalid).
4. Write a pinned `known_hosts` for `github.com` from the **committed**
   `.github/known_hosts-github.com` -- GitHub's own published SSH host
   public keys (independently re-derived for this task from
   `https://api.github.com/meta` and cross-checked against GitHub's own
   docs page listing the same fingerprints -- see "Where the pinned
   known_hosts came from" below), never `ssh-keyscan` at runtime (which
   trusts whatever key the network hands back the first time -- exactly
   the MITM risk pinning is meant to avoid).
5. Write the deploy key from `secrets.WINGDEX_STATE_DEPLOY_KEY` to a
   `chmod 600` file under `$RUNNER_TEMP` (never logged, never echoed).
6. `scripts/state-restore.sh` -- clone the private repo's current
   snapshot into `data/nhl/`/`data/pwhl/` (see `docs/OPERATIONS.md`
   "State design").
7. `scripts/refresh.sh`, with the mode's own flags (`--canary` /
   `--catch-up` / plain), `WINGDEX_BASE_PATH`/`WINGDEX_SITE_URL` set from
   GitHub's own `GITHUB_REPOSITORY`/`GITHUB_REPOSITORY_OWNER` env vars
   (never hardcoded, never re-derived from `${{ github.event.* }}`).
8. Read `data/last-refresh.json`'s own `outcome` into a step (and job)
   output.
9. Upload `site/dist` as the Pages artifact -- only if `outcome` isn't
   `failed` and mode isn't `canary` (a canary never builds; there's
   nothing to upload).
10. `scripts/state-save.sh` -- only if `outcome` isn't `failed` (never
    persist a known-bad run's output; `state-save.sh` has its own,
    independent check for exactly this too, in case this gate ever had a
    bug).
11. Write a job summary (`scripts/build_job_summary.py` -- outcome, per-
    league calls-used/cap, games ingested, build/swap outcome, or the
    canary results) to `$GITHUB_STEP_SUMMARY`. Always runs, even on
    failure, since the summary IS the diagnostic.
12. `::warning::` annotation if `outcome` is `partial`.
13. Remove the deploy key file (`if: always()`).
14. Fail the job (`exit 1`) if `outcome` is `failed`. This is the LAST
    step, after state-save/artifact-upload have already run for a
    partial outcome -- a failed outcome never gets that far in the first
    place (those steps are already gated on `outcome != 'failed'`).

**`deploy`** (`needs: refresh`, only reached at all if `refresh`
succeeded -- GitHub's own default `needs` behavior, not overridden):
one step, `actions/deploy-pages@<sha>`, gated additionally on
`needs.refresh.outputs.mode != 'canary' && (github.event_name ==
'schedule' || inputs.deploy == true)` -- never deploys for a canary run,
and for a manual dispatch, only when the `deploy` input was left/set
true.

### Injection safety

- No `${{ github.event.* }}` or `${{ inputs.* }}` is interpolated
  directly into any `run:` script body -- every value that needs to
  reach a shell script is passed through that step's own `env:` block
  first and read as a shell variable (`$WINGDEX_MODE`, etc.). This
  workflow has no externally-triggerable event at all (see "Triggers"
  above), so there's no untrusted input to inject in the first place --
  the pattern is still followed as a matter of hygiene, and
  `pipeline/tests/test_nightly_workflow_lint.py` asserts it holds.
- No secret is ever echoed, printed, or logged; no step uses `set -x`
  anywhere near a secret.

### Where the pinned `known_hosts` came from

`.github/known_hosts-github.com`'s three lines were fetched directly
from GitHub's own public, unauthenticated API endpoint,
`https://api.github.com/meta` (the `ssh_keys` array), then each one's
SHA256 fingerprint was computed locally (`hashlib.sha256` over the
decoded base64) and cross-checked against the fingerprints GitHub's own
docs page publishes
(`docs.github.com/.../githubs-ssh-key-fingerprints`) -- all three
matched exactly:

| Key type | Fingerprint |
|---|---|
| `ssh-rsa` | `SHA256:uNiVztksCsDhcc0u9e8BujQXVUpKZIDTMczCvj3tD2s` |
| `ecdsa-sha2-nistp256` | `SHA256:p2QAMXNIC1TJYWeIOttrVc98/R1BUFWu3/LiyKgUfQM` |
| `ssh-ed25519` | `SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU` |

`pipeline/tests/test_nightly_workflow_lint.py`'s `TestKnownHosts` class
re-derives these same fingerprints from the committed file and asserts
they still match -- a tampered or stale committed copy would fail that
test, not just silently ship.

## The owner's manual setup steps, in order

1. **Create the private companion repo** (any name, e.g.
   `wingdex-data`) under the same GitHub account, visibility **private**.
   Nothing needs to go in it yet -- `scripts/state-init.sh` (step 4
   below) creates its first commit.
2. **Create a deploy key scoped to that one repo, with write access**:
   on the private repo's own Settings -> Deploy keys -> "Add deploy
   key," generate an SSH key pair locally first (`ssh-keygen -t ed25519
   -C "wingdex-nightly" -f wingdex-deploy-key -N ""`, no passphrase --
   a passphrase would need typing in every automated run, which
   defeats the point), paste the **public** key there, check "Allow
   write access." Do not reuse this key anywhere else, and don't add it
   to the public repo at all -- a deploy key is scoped to exactly one
   repo by GitHub's own design.
3. **Add two secrets on the public (`wingdex`) repo** (Settings ->
   Secrets and variables -> Actions -> Secrets):
   - `WINGDEX_STATE_DEPLOY_KEY` -- the **private** half of the key pair
     from step 2, pasted in full (including the `-----BEGIN...-----`/
     `-----END...-----` lines).
   - `WINGDEX_STATE_REMOTE` -- the private repo's SSH clone URL, e.g.
     `git@github.com:<you>/wingdex-data.git`. Kept as a secret (not a
     plain variable) so the private repo's name/existence isn't visible
     in any public workflow log, even though knowing the URL alone
     grants no access without the key.
   - Leave `NIGHTLY_ENABLED` unset for now -- that's step 7.
4. **Seed the private repo from your own local `data/`**: on a machine
   that already has a populated local `data/nhl/`/`data/pwhl/` (from a
   real `uv run wingdex-pipeline run --source live` at some point), run
   `scripts/state-init.sh git@github.com:<you>/wingdex-data.git`. It
   prints exactly what it's about to push (which leagues, real sizes,
   file counts) and asks for confirmation first.
5. **Set the Pages source to GitHub Actions**: on the public repo's
   Settings -> Pages, under "Build and deployment," change Source from
   "Deploy from a branch" to **"GitHub Actions."** No branch picker is
   needed after this -- the workflow's own `deploy` job is the publisher.
6. **Run the canary first, by hand, before anything else**: Actions ->
   "Nightly refresh and deploy" -> "Run workflow" -> `mode: canary`. This
   makes **at most one** live call per league from GitHub's own cloud
   IP range and reports the raw HTTP status + exact User-Agent for each
   (see `docs/OPERATIONS.md`'s `--canary` section) -- writes nothing to
   the private repo, builds nothing, deploys nothing. See "Failure
   modes" below for what a block looks like and what to do about it.
7. **Run a manual full run with deploy, once the canary looks clean**:
   same "Run workflow" button, `mode: normal`, `deploy: true`. Check the
   job summary and, once it's deployed, the live Pages URL.
8. **Enable the schedule**: on the public repo's Settings -> Secrets and
   variables -> Actions -> Variables, add `NIGHTLY_ENABLED` = `true`.
   From the next scheduled tick onward, the job runs on its own.

## Failure modes

- **The league's feed blocks GitHub's cloud IPs (or looks like it
  might).** This is exactly what the canary step (6, above) exists to
  surface before it costs real call budget. Its job summary shows, per
  league, `ok` (true/false), `http_status` (the real code the remote
  sent back -- `403`/`429`/a 5xx all look different and mean different
  things), and `error` (the exception text when there was no HTTP
  response at all -- a connection error or timeout, meaning the request
  likely never reached the league's edge/WAF at all, a different problem
  than an explicit block). A block is reported once and never retried
  (`network_canary`'s own `max_retries=0`) -- it's a probe, not a second
  chance at being rude. If this happens for real: there is no documented
  workaround in this repo today (no proxy, no alternate egress) -- the
  honest options are accepting that this pipeline can only run from a
  network the league's feed doesn't block (back to running
  `scripts/refresh.sh` locally/via `launchd`/`cron`, per
  `docs/OPERATIONS.md`'s "Scheduling" section), or revisiting this once
  there's a concrete blocked response to look at.
- **A failed run** (`outcome: "failed"`): the `refresh` job exits
  non-zero, `deploy` never runs (GitHub's own default `needs`-skip
  behavior), nothing is saved to the private companion repo, and GitHub
  Pages keeps serving whatever it already had live. Diagnose from the
  job summary and the full job log (same fields `docs/OPERATIONS.md`'s
  "Reading the status file" documents, since this is the exact same
  `data/last-refresh.json` a local run writes).
- **A partial run** (`outcome: "partial"`): one league, or the team-
  record reconciliation check, didn't fully succeed, but there's
  something real to publish -- the job still deploys and saves state,
  and gets a visible `::warning::` annotation plus a note in the job
  summary. This is the same `"partial"` outcome `docs/OPERATIONS.md`
  already documents for a local run (one league failing while the other
  succeeds, or a reconciliation mismatch that survived one retry) -- the
  workflow doesn't invent a new meaning for it, just surfaces it more
  visibly (an Actions annotation, not just a log line).

## Scheduled workflows and the 60-day inactivity rule

Confirmed from GitHub's own current docs
(`docs.github.com/en/actions/using-workflows/events-that-trigger-workflows`,
the `schedule` section's own note, fetched verbatim for this task):

> "In a public repository, scheduled workflows are automatically
> disabled when no repository activity has occurred in 60 days."

This repo is public, so this applies. **Mitigation:** the doc also notes
that a write-access commit changing the scheduled workflow's own cron
expression reactivates a disabled schedule. In practice, this project's
own commit cadence (the owner actively develops it) means 60 days of
*zero* repository activity is unlikely during active development -- but
once it's running quietly and "finished," that's exactly the scenario
where this could silently bite: the schedule stops firing with no
obvious signal beyond "the site stopped updating." No automated
mitigation is built for this (doing so from inside the workflow itself
is circular -- a disabled schedule can't run code to re-enable itself).
**Documented reminder, not automated:** if the site looks stale, check
Actions -> "Nightly refresh and deploy" for a "This scheduled workflow
is disabled" banner before assuming something else broke; any commit to
`.github/workflows/nightly.yml` (even a no-op one, like updating this
comment) re-enables it per the behavior quoted above.

## Public launch

Added by a later task (public-launch-prep, 2026-12-30), once the owner
confirmed the repo will be public, under his own personal GitHub
account, with his username being his real full name (his own informed
decision -- not re-litigated here). This section is the owner's own
checklist, in order, for that specific move: going from "the CI design
above exists" to "the repo is actually public." **Nothing on this list
was done by any automated task** -- creating repos, keys, secrets,
rewriting history, and changing GitHub settings are all explicitly the
owner's own actions, never something delegated to run on his behalf.

**Do not flip anything public until every box below is ticked.** A
public repo can be cloned, forked, and cached by others within minutes
of the first push -- there's no "undo" for anything missed beforehand.

### 0. Account hardening (before anything else)

- Turn on two-factor authentication (or a passkey) on the GitHub
  account that will own the public repo, if it isn't on already --
  Settings -> Password and authentication. A public repo under a named
  account is a bigger target for account takeover than a private one.

### 1. Back up the repo, as it exists today

```sh
git clone --mirror /Volumes/Earth/Code/wingdex /somewhere/outside/the/repo/wingdex-backup.git
```

A `--mirror` clone captures every branch, tag, and ref exactly as they
are right now -- a safety net before any history rewrite in the next
step. Keep it somewhere that is NOT inside this repo's own working
tree (so a future `.gitignore` change or `git clean` can never touch
it).

### 2. Rewrite commit author/committer identity (confirmed necessary)

**Finding, confirmed this task:** every commit in this repo's history
(19 as of this writing) carries the owner's real personal email address
as both author and committer, under two different display names that
share that one address (`git log --format='%an|%ae' | sort -u` shows
this directly -- re-run it yourself as a final check). A plain `git log`
on a public repo shows this, unredacted, to anyone. **This must be
fixed before the first push to any public remote, never after** -- once
pushed, old commits can be mirrored/forked within minutes, and a
history rewrite on an already-public repo doesn't retroactively un-leak
what's already been cloned.

GitHub's own commit-email-privacy settings (the "keep my email
addresses private" toggle, and the companion setting to block a
command-line push whose most recent commit exposes a personal address)
are confirmed **forward-only** by GitHub's own docs -- they protect
future commits, never commits already in this repo's history. Only a
real history rewrite fixes the existing 19.

**Tool: `git filter-repo`** (the actively maintained, GitHub-recommended
tool -- not the older, officially deprecated `git filter-branch`, and
not BFG unless this repo were much bigger, which it isn't). Install it
first (`pip install git-filter-repo` or `brew install git-filter-repo`
on macOS) if it isn't already present.

1. Find your own real GitHub noreply address on **Settings -> Emails**
   (the exact format, commonly `ID+username@users.noreply.github.com`,
   needs confirming on your own account page -- don't guess it).
2. Write a mailmap file **outside this repo**, e.g.
   `/tmp/wingdex-mailmap.txt` (never inside the working tree, and never
   add it to a commit -- it exists only as a one-time input to the
   command below, and contains your real address in plain text):
   ```
   Your Name <ID+username@users.noreply.github.com> <your-real-email>
   ```
   One line is enough even though two different display names appear in
   history -- `git filter-repo`'s mailmap matches by the trailing
   `<your-real-email>` alone (regardless of what name was attached to
   it) and rewrites every matching commit to the name/address on the
   left.
3. From the repo root:
   ```sh
   git filter-repo --mailmap /tmp/wingdex-mailmap.txt
   ```
   **This rewrites every commit's hash** (author/committer identity is
   part of what a commit hash covers) -- this is expected and is the
   entire point; it's also exactly why step 1 (the backup) happens
   first and why this must happen before any public push, never after.
4. Verify:
   ```sh
   git log --format='%an <%ae>' | sort -u
   ```
   Confirm only the new name/noreply address appears, nowhere the old
   real address.
5. Securely delete the scratch mailmap file (`rm /tmp/wingdex-mailmap.txt`
   -- it contained your real address).
6. Re-check `.git/config`'s remote URL and any local clone/backup
   (including the mirror from step 1, which still has the OLD history --
   either discard it once step 4 confirms the rewrite worked, or keep it
   somewhere that will never itself be pushed anywhere).

### 3. Create the public repo and push

Create the new repository on GitHub (public, under your account), add
it as a remote, and push the rewritten history. Standard `git remote
add` / `git push -u origin main` -- nothing project-specific here.

### 4. Repository settings (before announcing it anywhere)

All under this repo's own Settings:

- **Branch protection / a ruleset on `main`:** require pull requests
  (or at minimum disallow direct force-pushes and branch deletion) --
  Settings -> Rules (or the older Branches -> Branch protection rules).
  No force push, no deletion, on `main`.
- **Actions permissions:** Settings -> Actions -> General -> restrict
  to "Allow GitHub Actions created by GitHub, and select non-GitHub
  Actions" with an explicit allowlist containing only the exact pinned
  third-party action this workflow uses (`astral-sh/setup-uv`) --
  never "Allow all actions."
- **Workflows from fork pull requests require approval:** same General
  settings page, "Require approval for all outside collaborators" (or
  stricter) -- this workflow has no `pull_request` trigger at all (see
  "The workflow" above), but this setting is a second, repo-level
  backstop in case that ever changes.
- **Workflow permissions default to read-only:** same page, "Workflow
  permissions" -> "Read repository contents permission" (not "Read and
  write") -- matches this workflow's own `permissions: contents: read`
  top-level default, as a second backstop.
- **Secret scanning + push protection:** Settings -> Code security ->
  turn both on. Push protection blocks a push that contains a
  recognizable secret pattern before it ever reaches the remote.
- **Dependabot alerts + security updates:** same Code security page,
  turn both on (`.github/dependabot.yml`, already in this repo, handles
  routine version-bump PRs; this is the separate "alert me about a known
  vulnerability" toggle).
- **Private vulnerability reporting:** same Code security page, turn on
  -- lets someone report a security issue privately instead of via a
  public issue (see `SECURITY.md`, already in this repo, which points
  there).
- **Pages source:** Settings -> Pages -> Source = "GitHub Actions" (see
  step 5 in "The owner's manual setup steps, in order" above, if not
  already done). Confirm "Enforce HTTPS" is checked once a Pages URL
  exists (it's on by default for a `github.io` URL; this is a quick
  confirmation, not a step that needs doing).

### 5. Point the contact URL at the real repo

`config/contact.json`'s `user_agent_contact_url` is still the
placeholder (`https://example.invalid/wingdex-contact`) as of this
writing -- the preflight step in `.github/workflows/nightly.yml` fails
closed on exactly this until it's fixed. Once the repo is public and
its URL is known:

```json
{
  "placeholder_contact_url": "https://example.invalid/wingdex-contact",
  "user_agent_contact_url": "https://github.com/<your-username>/wingdex/issues"
}
```

Confirm the placeholder check now passes:

```sh
cd pipeline && uv run python -m wingdex_pipeline.contact_config --check
```

It should print `real`, not `placeholder`. This is also the one piece
of `docs/PAGES-LAUNCH.md`'s original "owner's manual setup steps"
(steps 1-8, above) that depends on the repo already existing publicly,
so it naturally happens here, after step 3.

### 6. Final check before flipping the schedule on

Once every box above is checked, continue with "The owner's manual
setup steps, in order" above (steps 1-8: private companion repo, deploy
key, secrets, seed state, Pages source, canary, manual full run,
`NIGHTLY_ENABLED`) if not already done.

## Out of scope for this task

Live sports-API calls beyond the one-per-league canary; creating the
private repo, deploy key, secrets, or variables on the owner's behalf;
changing any GitHub repository setting; rewriting git history; hosting
alternatives (covered separately in `docs/HOSTING-OPTIONS.md`, now
superseded in priority by this public-Pages decision); new site
features or a restyling pass. **The public-launch-prep task above is
subject to the same boundary**: it documents and prepares, but performs
none of "Public launch" section's own steps on the owner's behalf
either.
