"""A small, polite, resilient HTTP client wrapper.

Both the NHL and PWHL APIs are unofficial and undocumented. Being a
considerate API citizen here means: a descriptive User-Agent identifying
the project (not a browser UA pretending to be something else), a minimum
gap between requests even though neither API has published a rate limit,
following redirects (api-web.nhle.com 307-redirects some calls), and --
since this will eventually run unattended every night -- defending itself
against its own bugs and against the API misbehaving:

- **A hard per-run call budget** (`max_calls_per_run`). A real run uses on
  the order of dozens of calls (see docs/DATA-SOURCES.md /
  peers.py for the accounting). This is bug containment, not a tuning
  knob: if something loops, it stops hammering the API instead of
  running away.
- **A circuit breaker** on repeated 429/5xx responses: after
  `max_consecutive_failures` in a row, the session stops making further
  requests for the rest of the run. Repeated server errors from an
  unofficial API are a sign something is wrong upstream, not a blip worth
  pushing through.
- **Exponential backoff with jitter** on retryable failures (429, 5xx,
  connection errors, timeouts), honoring a `Retry-After` header when the
  server sends one.
- **Explicit request timeouts** on every call.

Non-retryable 4xx responses (404, etc.) raise immediately with no retry --
that's a real problem (bad game id, broken URL), not a transient one.
"""

from __future__ import annotations

import random
import sys
import time
from pathlib import Path
from typing import Any

import requests

from wingdex_pipeline.contact_config import ContactConfigError, contact_url, is_placeholder_contact
from wingdex_pipeline.league_config import project_slug as _league_project_slug
from wingdex_pipeline.schema_validate import SchemaValidationError

# Fallback only for the (should-never-happen-in-this-repo) case where
# config/contact.json itself is missing/invalid -- http.py must still be
# able to build SOME honest User-Agent rather than crash on import; the
# placeholder-contact warning below still fires in that case too (an
# unreadable config is treated the same as "still a placeholder," not
# silently skipped).
_FALLBACK_CONTACT_URL = "https://example.invalid/wingdex-contact"

# Same reasoning, for config/leagues.json's project_slug (two-brand-config
# task, 2027-01-01): the User-Agent's product token used to be the
# hardcoded literal "wingdex-fan-analytics" -- it now derives from
# project_slug() so a future repo rename is a one-line config edit, not a
# code change, but http.py must still build SOME honest User-Agent if
# config/leagues.json itself is ever missing/invalid.
_FALLBACK_PROJECT_SLUG = "wingdex"


def _project_slug_or_fallback() -> str:
    try:
        return _league_project_slug()
    except (OSError, ValueError, KeyError, SchemaValidationError):
        return _FALLBACK_PROJECT_SLUG


def _build_user_agent() -> str:
    try:
        url = contact_url()
    except ContactConfigError:
        url = _FALLBACK_CONTACT_URL
    slug = _project_slug_or_fallback()
    return f"{slug}-fan-analytics/0.1 (+{url}; nightly fan analytics pipeline)"


def _warn_if_placeholder_contact() -> None:
    """User-Agent-contact task (2026-12-30): a SECOND, independent
    warning layer from scripts/refresh.sh's own (also independent)
    check -- this one fires for ANY caller that builds a live
    RateLimitedSession, including a by-hand `uv run wingdex-pipeline
    run --source live` that bypasses refresh.sh entirely. Printed once
    per session construction (not per request) to avoid log spam.
    """
    try:
        placeholder = is_placeholder_contact()
    except ContactConfigError:
        placeholder = True  # unreadable config: treat the same as "still a placeholder"
    if placeholder:
        print(
            "[wingdex-pipeline] WARNING: the User-Agent contact URL in config/contact.json "
            "is still the placeholder -- replace user_agent_contact_url with a real, "
            "resolving URL (no personal name or email) before relying on this at any real "
            "live-call volume. See that file's own $comment.",
            file=sys.stderr,
        )


USER_AGENT = _build_user_agent()

DEFAULT_MIN_INTERVAL_SECONDS = 1.0
DEFAULT_TIMEOUT_SECONDS = 15.0
# A full from-scratch backfill of one team's season (~82 games) plus the
# league-wide peer pull (~19 calls) is ~101 calls. 300 leaves generous
# headroom for retries without allowing a runaway loop to do real damage.
DEFAULT_MAX_CALLS_PER_RUN = 300
DEFAULT_MAX_RETRIES = 3
DEFAULT_MAX_CONSECUTIVE_FAILURES = 3

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class CallBudgetExceededError(Exception):
    """Raised when a single pipeline run would exceed its hard call cap."""


class CircuitBreakerOpenError(Exception):
    """Raised after too many consecutive 429/5xx responses (or connection
    failures). The session refuses all further requests for the rest of
    its lifetime -- start a new RateLimitedSession (i.e. a new pipeline
    run) to try again.
    """


def _parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


class RateLimitedSession:
    """requests.Session wrapper used for every live call this pipeline
    makes. Not configurable away from "polite" via CLI flags on purpose --
    this is a $0, unaffiliated fan project and the APIs it depends on
    could disappear if we're rude guests.
    """

    def __init__(
        self,
        min_interval_seconds: float = DEFAULT_MIN_INTERVAL_SECONDS,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_calls_per_run: int = DEFAULT_MAX_CALLS_PER_RUN,
        max_retries: int = DEFAULT_MAX_RETRIES,
        max_consecutive_failures: int = DEFAULT_MAX_CONSECUTIVE_FAILURES,
        call_count_path: Path | str | None = None,
    ) -> None:
        _warn_if_placeholder_contact()
        self._session = requests.Session()
        self._session.headers["User-Agent"] = USER_AGENT
        self._min_interval_seconds = min_interval_seconds
        self._timeout_seconds = timeout_seconds
        self._max_calls_per_run = max_calls_per_run
        self._max_retries = max_retries
        self._max_consecutive_failures = max_consecutive_failures
        # Durable call-count accounting (crash-accounting task,
        # 2026-12-30): `call_count` below is already accurate in
        # memory at any point, but a crash mid-run (an uncaught
        # exception, e.g. a CompletenessError) means nothing ever reads
        # it -- `scripts/refresh.sh`'s own --json-summary file is only
        # written at the END of a successful run, so a run that died
        # partway through reported NO calls used at all, even though it
        # may have spent dozens. When `call_count_path` is given, every
        # single successful request OVERWRITES that file with the
        # current running count (plain integer text, no JSON needed for
        # one number) -- so even a crash leaves behind an accurate,
        # as-of-last-call count for refresh.sh to read regardless of
        # the run's exit code. One tiny file write per call is
        # negligible at this pipeline's real call volumes (well under
        # 300/run).
        self._call_count_path = Path(call_count_path) if call_count_path is not None else None

        self._last_request_at: float | None = None
        self._call_count = 0
        self._consecutive_failures = 0
        self._circuit_open = False
        self._write_call_count()

    @property
    def call_count(self) -> int:
        """How many live HTTP requests this session has actually made so
        far this run (including retried attempts -- a retry still counts,
        since it's still one real request against the upstream API). Used
        by `scripts/refresh.sh` (via `cli.py`'s `--json-summary`) to report
        "calls used vs. cap" in the nightly status file -- read-only, never
        used internally to change behavior (that's `_check_budget`'s job).
        """
        return self._call_count

    def _write_call_count(self) -> None:
        if self._call_count_path is None:
            return
        try:
            self._call_count_path.parent.mkdir(parents=True, exist_ok=True)
            self._call_count_path.write_text(str(self._call_count), encoding="utf-8")
        except OSError:
            # Durable accounting is a nice-to-have for refresh.sh's
            # status reporting, never something a real pipeline run
            # should fail over (a full disk / permissions problem here
            # is a separate, much bigger problem that will surface on
            # its own elsewhere).
            pass

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        data, _raw_bytes = self._get(url, params)
        return data

    def get_json_with_raw(self, url: str, params: dict[str, Any] | None = None) -> tuple[Any, bytes]:
        """Like `get_json`, but also returns the exact raw response bytes
        as received (before JSON parsing) -- used wherever a caller needs
        to hash the raw response for provenance (see
        `sources.nhl.FetchedBoxscore`).
        """
        data, raw_bytes = self._get(url, params, parse_json=True)
        return data, raw_bytes

    def get_text_with_raw(self, url: str, params: dict[str, Any] | None = None) -> tuple[str, bytes]:
        """Like `get_json_with_raw`, but returns the response body as
        plain text instead of calling `.json()` on it -- needed for the
        PWHL/HockeyTech feed, whose every response is JSONP-wrapped (a
        leading `(` and trailing `)` around the JSON body, see
        docs/DATA-SOURCES.md section 2), which `requests`' own `.json()`
        cannot parse directly. `sources/pwhl.py` strips the wrapper and
        parses the JSON itself. Shares every retry/backoff/circuit-
        breaker/call-budget behavior with `get_json_with_raw` -- this is
        the same underlying `_get`, just skipping the JSON parse step.
        """
        text, raw_bytes = self._get(url, params, parse_json=False)
        return text, raw_bytes

    def _get(self, url: str, params: dict[str, Any] | None, *, parse_json: bool = True) -> tuple[Any, bytes]:
        if self._circuit_open:
            raise CircuitBreakerOpenError(
                f"Circuit breaker already open after {self._consecutive_failures} "
                "consecutive failures this run; refusing further requests."
            )

        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            self._check_budget()
            self._wait_for_slot()
            self._call_count += 1
            self._write_call_count()

            try:
                response = self._session.get(
                    url, params=params, timeout=self._timeout_seconds, allow_redirects=True
                )
            except requests.RequestException as exc:
                self._last_request_at = time.monotonic()
                last_exc = exc
                self._register_failure(attempt, exc, retry_after=None)
                continue

            self._last_request_at = time.monotonic()

            if response.status_code in RETRYABLE_STATUS_CODES:
                last_exc = requests.HTTPError(f"{response.status_code} from {url}", response=response)
                retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                self._register_failure(attempt, last_exc, retry_after=retry_after)
                continue

            response.raise_for_status()  # non-retryable 4xx raises immediately, no retry
            self._consecutive_failures = 0
            if parse_json:
                return response.json(), response.content
            return response.text, response.content

        assert last_exc is not None
        raise last_exc

    def _check_budget(self) -> None:
        if self._call_count >= self._max_calls_per_run:
            raise CallBudgetExceededError(f"Per-run call budget of {self._max_calls_per_run} exceeded.")

    def _register_failure(self, attempt: int, exc: Exception, *, retry_after: float | None) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= self._max_consecutive_failures:
            self._circuit_open = True
            raise CircuitBreakerOpenError(
                f"{self._consecutive_failures} consecutive failures (most recent: "
                f"{exc!r}); circuit breaker open, refusing further requests this run."
            ) from exc
        if attempt >= self._max_retries:
            return  # out of retries; caller's loop will raise last_exc
        self._sleep_backoff(attempt, retry_after)

    def _sleep_backoff(self, attempt: int, retry_after: float | None) -> None:
        if retry_after is not None:
            time.sleep(retry_after)
            return
        base_delay = 2**attempt
        jitter = random.uniform(0, 1)
        time.sleep(base_delay + jitter)

    def _wait_for_slot(self) -> None:
        if self._last_request_at is None:
            return
        elapsed = time.monotonic() - self._last_request_at
        remaining = self._min_interval_seconds - elapsed
        if remaining > 0:
            time.sleep(remaining)
