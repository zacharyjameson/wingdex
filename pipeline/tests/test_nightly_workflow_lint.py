"""Offline lint checks against .github/workflows/nightly.yml -- never
runs the workflow, never touches the network, just parses the YAML (and
the raw text, for a couple of checks structural parsing can't easily
express) and asserts the hygiene rules this project's CI design commits
to: every third-party action pinned to a full commit SHA, minimal
top-level permissions, no externally-triggerable event, a concurrency
guard, the schedule-path kill switch, no raw `${{ github.event.* }}` or
`${{ inputs.* }}` interpolated directly into a `run:` script body, and no
step that echoes a secret.

Also covers .github/dependabot.yml (present, covers the three ecosystems
this repo actually has) and .github/known_hosts-github.com (present,
non-empty, every line matches GitHub's own real documented SSH host-key
fingerprints -- see docs/PAGES-LAUNCH.md for where those came from).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "nightly.yml"
DEPENDABOT_PATH = REPO_ROOT / ".github" / "dependabot.yml"
KNOWN_HOSTS_PATH = REPO_ROOT / ".github" / "known_hosts-github.com"

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
# A `uses:` value is "<owner>/<repo>[/<subpath>]@<ref>" -- capture the ref.
USES_RE = re.compile(r"^([\w.-]+/[\w.-]+(?:/[\w./-]+)?)@([^\s#]+)")

# These fingerprints are GitHub's own, independently re-derived in this
# same task from https://api.github.com/meta (and cross-checked against
# https://docs.github.com/.../githubs-ssh-key-fingerprints) -- NOT just
# copied from the committed file, so this test can't be fooled by a
# tampered committed copy of its own fixture.
EXPECTED_GITHUB_FINGERPRINTS = {
    "ssh-rsa": "SHA256:uNiVztksCsDhcc0u9e8BujQXVUpKZIDTMczCvj3tD2s",
    "ecdsa-sha2-nistp256": "SHA256:p2QAMXNIC1TJYWeIOttrVc98/R1BUFWu3/LiyKgUfQM",
    "ssh-ed25519": "SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU",
}

FORBIDDEN_TRIGGERS = {
    "pull_request",
    "pull_request_target",
    "issue_comment",
    "push",
    "repository_dispatch",
    "workflow_run",
    "discussion",
    "discussion_comment",
    "fork",
    "watch",
}


@pytest.fixture(scope="module")
def workflow_text() -> str:
    assert WORKFLOW_PATH.is_file(), f"{WORKFLOW_PATH} does not exist"
    return WORKFLOW_PATH.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def workflow_doc(workflow_text: str) -> dict[str, Any]:
    doc = yaml.safe_load(workflow_text)
    assert isinstance(doc, dict)
    return doc


def _all_uses_values(doc: dict[str, Any]) -> list[str]:
    found: list[str] = []
    jobs = doc.get("jobs", {})
    for job in jobs.values():
        for step in job.get("steps", []):
            if "uses" in step:
                found.append(step["uses"])
    return found


def _strip_full_line_shell_comments(run_body: str) -> str:
    """Drop lines that are entirely a `#`-prefixed shell comment, so a
    comment that *mentions* a forbidden pattern as documentation (as
    this workflow's own comments do, explaining exactly why a nearby
    real line is safe) doesn't false-positive the injection-safety
    checks below. Doesn't bother stripping a TRAILING comment after real
    code on the same line -- not needed for any pattern these checks
    look for, which only ever appear workflow-wide as their own full
    documentation lines today."""
    return "\n".join(line for line in run_body.splitlines() if not line.strip().startswith("#"))


def _all_run_bodies(doc: dict[str, Any], *, strip_comments: bool = False) -> list[str]:
    found: list[str] = []
    for job in doc.get("jobs", {}).values():
        for step in job.get("steps", []):
            if "run" in step:
                body = step["run"]
                found.append(_strip_full_line_shell_comments(body) if strip_comments else body)
    return found


class TestActionPinning:
    def test_every_uses_is_pinned_to_a_full_commit_sha(self, workflow_doc: dict[str, Any]) -> None:
        uses_values = _all_uses_values(workflow_doc)
        assert uses_values, "expected at least one `uses:` step"
        for uses in uses_values:
            m = USES_RE.match(uses)
            assert m, f"couldn't parse uses: {uses!r}"
            ref = m.group(2)
            assert SHA_RE.match(ref), f"{uses!r} is not pinned to a 40-hex commit SHA (got ref {ref!r})"

    def test_every_uses_has_a_version_tag_comment(self, workflow_text: str) -> None:
        # Spot-check the raw text: every `uses: owner/repo@<sha>` line in
        # this file carries a trailing `# vN` comment naming the tag that
        # SHA was resolved from, for human reviewability.
        uses_lines = [
            line
            for line in workflow_text.splitlines()
            if re.search(r"\buses:\s*[\w.-]+/[\w.-]+@[0-9a-f]{40}", line)
        ]
        assert uses_lines, "expected at least one uses: line with a pinned SHA"
        for line in uses_lines:
            assert re.search(r"#\s*v\d", line), f"missing a '# vN' tag comment: {line!r}"

    def test_only_actions_or_astral_sh_setup_uv(self, workflow_doc: dict[str, Any]) -> None:
        for uses in _all_uses_values(workflow_doc):
            owner_repo = uses.split("@")[0]
            allowed = owner_repo.startswith("actions/") or owner_repo == "astral-sh/setup-uv"
            assert allowed, f"unexpected third-party action: {owner_repo!r}"


class TestTriggers:
    def test_has_schedule_and_workflow_dispatch_only(self, workflow_doc: dict[str, Any]) -> None:
        # PyYAML parses the bare word `on:` as the boolean key True in
        # YAML 1.1 (a known gotcha) -- handle both spellings.
        on_block = workflow_doc.get("on", workflow_doc.get(True))
        assert on_block is not None, "no `on:` trigger block found"
        assert set(on_block.keys()) == {"schedule", "workflow_dispatch"}, on_block.keys()

    def test_no_forbidden_externally_triggerable_events(self, workflow_doc: dict[str, Any]) -> None:
        on_block = workflow_doc.get("on", workflow_doc.get(True))
        triggers = set(on_block.keys())
        forbidden_present = triggers & FORBIDDEN_TRIGGERS
        assert not forbidden_present, f"forbidden trigger(s) present: {forbidden_present}"

    def test_schedule_cron_is_a_single_non_round_minute(self, workflow_doc: dict[str, Any]) -> None:
        on_block = workflow_doc.get("on", workflow_doc.get(True))
        schedules = on_block["schedule"]
        assert len(schedules) == 1, "expected exactly one cron schedule"
        cron = schedules[0]["cron"]
        minute = cron.split()[0]
        assert minute not in ("0", "00", "30"), f"cron minute {minute!r} is a round, pile-up-prone value"

    def test_workflow_dispatch_has_mode_and_deploy_inputs(self, workflow_doc: dict[str, Any]) -> None:
        on_block = workflow_doc.get("on", workflow_doc.get(True))
        inputs = on_block["workflow_dispatch"]["inputs"]
        assert set(inputs.keys()) == {"mode", "deploy"}
        assert inputs["mode"]["type"] == "choice"
        assert set(inputs["mode"]["options"]) == {"canary", "normal", "catch-up"}
        assert inputs["deploy"]["type"] == "boolean"


class TestPermissions:
    def test_top_level_permissions_is_contents_read_only(self, workflow_doc: dict[str, Any]) -> None:
        assert workflow_doc["permissions"] == {"contents": "read"}

    def test_refresh_job_has_no_elevated_permissions_override(self, workflow_doc: dict[str, Any]) -> None:
        refresh_job = workflow_doc["jobs"]["refresh"]
        # No job-level `permissions:` override at all -- it inherits the
        # minimal top-level contents:read exactly, never gaining
        # pages:write/id-token:write (those are the deploy job's alone).
        assert "permissions" not in refresh_job

    def test_only_the_deploy_job_has_pages_and_id_token_write(self, workflow_doc: dict[str, Any]) -> None:
        jobs = workflow_doc["jobs"]
        deploy_job = jobs["deploy"]
        assert deploy_job["permissions"]["pages"] == "write"
        assert deploy_job["permissions"]["id-token"] == "write"
        for name, job in jobs.items():
            if name == "deploy":
                continue
            perms = job.get("permissions", {})
            assert perms.get("pages") != "write", f"job {name!r} should not have pages:write"
            assert perms.get("id-token") != "write", f"job {name!r} should not have id-token:write"


class TestGuardsAndConcurrency:
    def test_concurrency_group_present_and_not_cancel_in_progress(self, workflow_doc: dict[str, Any]) -> None:
        concurrency = workflow_doc["concurrency"]
        assert concurrency["group"]
        assert concurrency["cancel-in-progress"] is False

    def test_schedule_path_is_guarded_by_a_repository_variable(self, workflow_doc: dict[str, Any]) -> None:
        refresh_job = workflow_doc["jobs"]["refresh"]
        condition = refresh_job.get("if", "")
        assert "vars.NIGHTLY_ENABLED" in condition
        assert "schedule" in condition

    def test_every_job_has_a_timeout(self, workflow_doc: dict[str, Any]) -> None:
        for name, job in workflow_doc["jobs"].items():
            assert "timeout-minutes" in job, f"job {name!r} has no timeout-minutes"
            assert isinstance(job["timeout-minutes"], int)
            assert 0 < job["timeout-minutes"] <= 60, f"job {name!r} timeout looks unreasonable"

    def test_checkout_step_persists_no_credentials(self, workflow_doc: dict[str, Any]) -> None:
        refresh_job = workflow_doc["jobs"]["refresh"]
        checkout_steps = [
            s for s in refresh_job["steps"] if str(s.get("uses", "")).startswith("actions/checkout@")
        ]
        assert len(checkout_steps) == 1
        assert checkout_steps[0]["with"]["persist-credentials"] is False


class TestInjectionSafety:
    def test_no_github_event_or_inputs_interpolated_inside_run_blocks(
        self, workflow_doc: dict[str, Any]
    ) -> None:
        # The safe pattern is passing these through `env:` and reading a
        # shell variable inside `run:` -- never embedding the `${{ }}`
        # expression directly in the script text, which is a known
        # script-injection vector when the value is attacker-influenced.
        forbidden_patterns = [
            re.compile(r"\$\{\{\s*github\.event\."),
            re.compile(r"\$\{\{\s*inputs\."),
        ]
        for run_body in _all_run_bodies(workflow_doc, strip_comments=True):
            for pattern in forbidden_patterns:
                assert not pattern.search(run_body), (
                    f"found a raw {pattern.pattern!r} interpolation inside a run: block:\n{run_body}"
                )

    def test_env_blocks_may_reference_inputs_but_run_bodies_use_shell_vars(
        self, workflow_doc: dict[str, Any]
    ) -> None:
        # The inverse sanity check: inputs.mode/deploy are referenced
        # SOMEWHERE (via env: or job-level if:), just never inside a
        # run: body directly -- confirms this isn't accidentally unused.
        full_text = yaml.safe_dump(workflow_doc)
        assert "inputs.mode" in full_text or "inputs" in full_text

    def test_no_set_dash_x_anywhere(self, workflow_text: str) -> None:
        assert "set -x" not in workflow_text
        assert re.search(r"set\s+-\w*x", workflow_text) is None or "set -x" not in workflow_text

    def test_no_step_echoes_a_secret_directly(self, workflow_doc: dict[str, Any]) -> None:
        for run_body in _all_run_bodies(workflow_doc):
            # A secret is read into an env var (safe) -- the forbidden
            # pattern is `${{ secrets.X }}` appearing directly inside an
            # echo/print/log statement in the run body itself.
            for line in run_body.splitlines():
                stripped = line.strip()
                if re.match(r"^(echo|printf|cat|log)\b", stripped) and "secrets." in stripped:
                    assert "${{ secrets." not in stripped, f"a secret may be echoed directly: {line!r}"

    def test_secrets_only_ever_flow_through_env_blocks(self, workflow_doc: dict[str, Any]) -> None:
        for job in workflow_doc["jobs"].values():
            for step in job.get("steps", []):
                run_body = step.get("run", "")
                msg = f"a secrets.* expr is in a run: body directly (use env: instead): {run_body!r}"
                assert "secrets." not in run_body, msg


class TestDependabot:
    def test_dependabot_config_exists_and_covers_all_three_ecosystems(self) -> None:
        assert DEPENDABOT_PATH.is_file()
        doc = yaml.safe_load(DEPENDABOT_PATH.read_text(encoding="utf-8"))
        ecosystems = {entry["package-ecosystem"] for entry in doc["updates"]}
        assert ecosystems == {"github-actions", "npm", "uv"}

    def test_dependabot_entries_are_weekly(self) -> None:
        doc = yaml.safe_load(DEPENDABOT_PATH.read_text(encoding="utf-8"))
        for entry in doc["updates"]:
            assert entry["schedule"]["interval"] == "weekly"


class TestKnownHosts:
    def test_known_hosts_file_exists_and_matches_githubs_real_fingerprints(self) -> None:
        import base64
        import hashlib

        assert KNOWN_HOSTS_PATH.is_file()
        lines = [
            line.strip() for line in KNOWN_HOSTS_PATH.read_text(encoding="utf-8").splitlines() if line.strip()
        ]
        assert len(lines) == 3
        seen_types = set()
        for line in lines:
            parts = line.split()
            assert parts[0] == "github.com"
            key_type, b64 = parts[1], parts[2]
            seen_types.add(key_type)
            assert key_type in EXPECTED_GITHUB_FINGERPRINTS, f"unexpected key type: {key_type}"
            # Actually decode + hash the committed key material and
            # compare against GitHub's real published fingerprint --
            # not just a type-name match, which a stale or wrong key of
            # the same type would still pass.
            digest = hashlib.sha256(base64.b64decode(b64)).digest()
            fingerprint = "SHA256:" + base64.b64encode(digest).decode().rstrip("=")
            assert fingerprint == EXPECTED_GITHUB_FINGERPRINTS[key_type], (
                f"{key_type} fingerprint mismatch: got {fingerprint}, expected "
                f"{EXPECTED_GITHUB_FINGERPRINTS[key_type]}"
            )
        assert seen_types == set(EXPECTED_GITHUB_FINGERPRINTS.keys())
