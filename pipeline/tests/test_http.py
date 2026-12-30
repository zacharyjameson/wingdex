"""Tests for the HTTP client's resilience behavior: call budget, circuit
breaker, retry/backoff, and timeouts. Uses a fake `requests.Session.get`
(no real network, no `responses`-style dependency) so these stay fast and
offline like every other test in this suite.
"""

from __future__ import annotations

from typing import Any

import pytest
import requests

from wingdex_pipeline.http import (
    CallBudgetExceededError,
    CircuitBreakerOpenError,
    RateLimitedSession,
)


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        json_data: Any = None,
        content: bytes = b"{}",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._json_data = json_data
        self.content = content
        self.headers = headers or {}

    def json(self) -> Any:
        return self._json_data

    def raise_for_status(self) -> None:
        if 400 <= self.status_code < 600:
            raise requests.HTTPError(f"{self.status_code} error", response=self)  # type: ignore[arg-type]


def _no_wait_session(**kwargs: Any) -> RateLimitedSession:
    """A session configured so tests don't actually sleep for politeness
    delays -- only the backoff/jitter sleeps under test are left real
    (and those are patched out per-test where timing matters).
    """
    return RateLimitedSession(min_interval_seconds=0.0, **kwargs)


class TestCallBudget:
    def test_raises_once_budget_exceeded(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = _no_wait_session(max_calls_per_run=2)
        monkeypatch.setattr(session._session, "get", lambda *a, **k: FakeResponse(json_data={"ok": True}))
        monkeypatch.setattr("time.sleep", lambda *_: None)

        session.get_json("https://example.test/a")
        session.get_json("https://example.test/b")
        with pytest.raises(CallBudgetExceededError):
            session.get_json("https://example.test/c")

    def test_successful_calls_within_budget_do_not_raise(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = _no_wait_session(max_calls_per_run=5)
        monkeypatch.setattr(session._session, "get", lambda *a, **k: FakeResponse(json_data={"ok": True}))
        for _ in range(5):
            assert session.get_json("https://example.test/x") == {"ok": True}


class TestCallCount:
    def test_call_count_starts_at_zero(self) -> None:
        session = _no_wait_session()
        assert session.call_count == 0

    def test_call_count_tracks_successful_requests(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = _no_wait_session()
        monkeypatch.setattr(session._session, "get", lambda *a, **k: FakeResponse(json_data={"ok": True}))
        session.get_json("https://example.test/a")
        session.get_json("https://example.test/b")
        assert session.call_count == 2

    def test_call_count_includes_retried_attempts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # A retry is still a real request against the upstream API, so it
        # must count -- this is what scripts/refresh.sh's "calls used"
        # status-file field reports, see http.py's call_count docstring.
        session = _no_wait_session(max_retries=2)
        monkeypatch.setattr("time.sleep", lambda *_: None)
        responses = [FakeResponse(status_code=503), FakeResponse(json_data={"ok": True})]
        monkeypatch.setattr(session._session, "get", lambda *a, **k: responses.pop(0))
        session.get_json("https://example.test/a")
        assert session.call_count == 2


class TestCircuitBreaker:
    def test_opens_after_consecutive_failures_and_blocks_further_calls(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session = _no_wait_session(max_retries=5, max_consecutive_failures=2)
        monkeypatch.setattr(session._session, "get", lambda *a, **k: FakeResponse(status_code=503))
        monkeypatch.setattr("time.sleep", lambda *_: None)

        with pytest.raises(CircuitBreakerOpenError):
            session.get_json("https://example.test/flaky")

        # Breaker is open now -- the *next* call must refuse immediately,
        # without even attempting a request.
        calls = []
        monkeypatch.setattr(
            session._session, "get", lambda *a, **k: calls.append(1) or FakeResponse(status_code=200)
        )
        with pytest.raises(CircuitBreakerOpenError):
            session.get_json("https://example.test/flaky")
        assert calls == []

    def test_successful_call_resets_consecutive_failure_count(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = _no_wait_session(max_retries=5, max_consecutive_failures=3)
        monkeypatch.setattr("time.sleep", lambda *_: None)
        responses = iter([FakeResponse(status_code=503), FakeResponse(json_data={"ok": True})])
        monkeypatch.setattr(session._session, "get", lambda *a, **k: next(responses))

        # One failure, then a success -- should not trip the breaker.
        assert session.get_json("https://example.test/x") == {"ok": True}

        # Now two more failures in a row (fresh count since the success
        # reset it) should still not exceed a threshold of 3.
        responses2 = iter(
            [FakeResponse(status_code=503), FakeResponse(status_code=503), FakeResponse(json_data={"ok": 2})]
        )
        monkeypatch.setattr(session._session, "get", lambda *a, **k: next(responses2))
        assert session.get_json("https://example.test/y") == {"ok": 2}


class TestRetryAndBackoff:
    def test_retries_on_retryable_status_then_succeeds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = _no_wait_session(max_retries=2, max_consecutive_failures=10)
        sleeps: list[float] = []
        monkeypatch.setattr("time.sleep", lambda s: sleeps.append(s))
        responses = iter([FakeResponse(status_code=503), FakeResponse(json_data={"ok": True})])
        monkeypatch.setattr(session._session, "get", lambda *a, **k: next(responses))

        result = session.get_json("https://example.test/retry")
        assert result == {"ok": True}
        assert len(sleeps) == 1  # one backoff sleep between the failure and the retry
        assert sleeps[0] >= 1.0  # base_delay=2**0=1 plus jitter in [0,1)

    def test_retry_after_header_is_honored_over_exponential_backoff(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session = _no_wait_session(max_retries=2, max_consecutive_failures=10)
        sleeps: list[float] = []
        monkeypatch.setattr("time.sleep", lambda s: sleeps.append(s))
        responses = iter(
            [
                FakeResponse(status_code=429, headers={"Retry-After": "3"}),
                FakeResponse(json_data={"ok": True}),
            ]
        )
        monkeypatch.setattr(session._session, "get", lambda *a, **k: next(responses))

        session.get_json("https://example.test/retry-after")
        assert sleeps == [3.0]

    def test_exhausts_retries_and_raises_last_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = _no_wait_session(max_retries=2, max_consecutive_failures=10)
        monkeypatch.setattr("time.sleep", lambda *_: None)
        monkeypatch.setattr(session._session, "get", lambda *a, **k: FakeResponse(status_code=500))

        with pytest.raises(requests.HTTPError):
            session.get_json("https://example.test/always-down")

    def test_non_retryable_4xx_raises_immediately_without_retry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session = _no_wait_session(max_retries=5, max_consecutive_failures=10)
        calls = []
        monkeypatch.setattr(
            session._session,
            "get",
            lambda *a, **k: calls.append(1) or FakeResponse(status_code=404),
        )
        with pytest.raises(requests.HTTPError):
            session.get_json("https://example.test/missing")
        assert len(calls) == 1  # no retries for a plain 404

    def test_connection_errors_are_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = _no_wait_session(max_retries=2, max_consecutive_failures=10)
        monkeypatch.setattr("time.sleep", lambda *_: None)
        attempts = {"n": 0}

        def fake_get(*args: Any, **kwargs: Any) -> FakeResponse:
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise requests.ConnectionError("boom")
            return FakeResponse(json_data={"ok": True})

        monkeypatch.setattr(session._session, "get", fake_get)
        assert session.get_json("https://example.test/flaky-conn") == {"ok": True}
        assert attempts["n"] == 2


class TestTimeoutsAndRawBytes:
    def test_timeout_is_passed_to_every_request(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = _no_wait_session(timeout_seconds=7.5)
        captured_kwargs: dict[str, Any] = {}

        def fake_get(*args: Any, **kwargs: Any) -> FakeResponse:
            captured_kwargs.update(kwargs)
            return FakeResponse(json_data={"ok": True})

        monkeypatch.setattr(session._session, "get", fake_get)
        session.get_json("https://example.test/timeout-check")
        assert captured_kwargs["timeout"] == 7.5

    def test_get_json_with_raw_returns_parsed_json_and_raw_bytes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session = _no_wait_session()
        monkeypatch.setattr(
            session._session,
            "get",
            lambda *a, **k: FakeResponse(json_data={"a": 1}, content=b'{"a": 1}'),
        )
        data, raw_bytes = session.get_json_with_raw("https://example.test/raw")
        assert data == {"a": 1}
        assert raw_bytes == b'{"a": 1}'


class TestPoliteMinimumInterval:
    def test_waits_at_least_min_interval_between_calls(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session = RateLimitedSession(min_interval_seconds=5.0)
        fake_get = lambda *a, **k: FakeResponse(json_data={"ok": True})  # noqa: E731
        monkeypatch.setattr(session._session, "get", fake_get)

        clock = {"t": 0.0}
        monkeypatch.setattr("time.monotonic", lambda: clock["t"])
        sleeps: list[float] = []

        def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)
            clock["t"] += seconds

        monkeypatch.setattr("time.sleep", fake_sleep)

        session.get_json("https://example.test/first")
        session.get_json("https://example.test/second")

        # Second call should have waited ~5s (the configured minimum
        # interval) since the clock didn't advance between calls on its own.
        assert sleeps == [5.0]
