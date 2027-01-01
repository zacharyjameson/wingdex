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


class TestDurableCallCount:
    """Crash-accounting task (2026-12-30): `call_count_path`, if given,
    must reflect the real spent-call count on disk at every point,
    including partway through a run that later crashes -- this is what
    lets scripts/refresh.sh report an accurate "calls used" even when
    the pipeline process itself exits non-zero mid-run (e.g. a real
    CompletenessError), instead of the status file showing nothing at
    all for that league.
    """

    def test_no_file_written_when_call_count_path_not_given(self, tmp_path) -> None:
        session = _no_wait_session()
        assert session._call_count_path is None
        # No path given at all -- nothing to assert on disk, just that
        # constructing/using the session doesn't require one.
        assert tmp_path.exists()

    def test_file_created_at_construction_with_zero(self, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
        path = tmp_path / "nested" / "call_count.txt"
        _no_wait_session(call_count_path=path)
        assert path.read_text(encoding="utf-8") == "0"

    def test_file_updated_after_every_successful_call(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = tmp_path / "call_count.txt"
        session = _no_wait_session(call_count_path=path)
        monkeypatch.setattr(session._session, "get", lambda *a, **k: FakeResponse(json_data={"ok": True}))

        session.get_json("https://example.test/a")
        assert path.read_text(encoding="utf-8") == "1"
        session.get_json("https://example.test/b")
        assert path.read_text(encoding="utf-8") == "2"

    def test_file_reflects_calls_spent_before_a_later_crash(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The whole point: a caller that crashes (e.g. CompletenessError
        # raised downstream in the pipeline, after some live calls
        # already succeeded) still leaves an accurate on-disk count --
        # the file was already written by the calls that happened
        # before the crash, independent of whatever raises afterward.
        path = tmp_path / "call_count.txt"
        session = _no_wait_session(call_count_path=path)
        monkeypatch.setattr(session._session, "get", lambda *a, **k: FakeResponse(json_data={"ok": True}))

        session.get_json("https://example.test/a")
        session.get_json("https://example.test/b")
        session.get_json("https://example.test/c")

        with pytest.raises(RuntimeError):
            raise RuntimeError("simulated downstream crash, e.g. CompletenessError")

        assert path.read_text(encoding="utf-8") == "3"

    def test_file_includes_retried_attempts_same_as_call_count(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        path = tmp_path / "call_count.txt"
        session = _no_wait_session(max_retries=2, call_count_path=path)
        monkeypatch.setattr("time.sleep", lambda *_: None)
        responses = [FakeResponse(status_code=503), FakeResponse(json_data={"ok": True})]
        monkeypatch.setattr(session._session, "get", lambda *a, **k: responses.pop(0))

        session.get_json("https://example.test/a")
        assert path.read_text(encoding="utf-8") == str(session.call_count) == "2"

    def test_unwritable_path_does_not_crash_a_real_call(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # A full disk / permissions problem writing this nice-to-have
        # accounting file must never take down a real pipeline run.
        session = _no_wait_session(call_count_path="/nonexistent-dir-for-test/count.txt")
        monkeypatch.setattr(session._session, "get", lambda *a, **k: FakeResponse(json_data={"ok": True}))
        assert session.get_json("https://example.test/a") == {"ok": True}
        assert session.call_count == 1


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


class TestUserAgentContact:
    """User-Agent-contact task (2026-12-30): USER_AGENT's contact URL
    now comes from config/contact.json (contact_config.py), not a
    hardcoded literal in this module -- and every RateLimitedSession
    construction warns loudly to stderr while that config still holds
    the placeholder value (the real committed config/contact.json
    still does, as of this task -- see test_contact_config.py's own
    TestLoadRealConfig for the matching assertion on that file
    directly).
    """

    def test_user_agent_embeds_the_configured_contact_url(self) -> None:
        from wingdex_pipeline.http import USER_AGENT

        assert "wingdex-fan-analytics/0.1" in USER_AGENT
        assert "example.invalid/wingdex-contact" in USER_AGENT

    def test_constructing_a_session_warns_while_the_contact_is_a_placeholder(
        self, capsys: pytest.CaptureFixture
    ) -> None:
        RateLimitedSession()
        err = capsys.readouterr().err
        assert "still the placeholder" in err
        assert "config/contact.json" in err

    def test_warning_does_not_fire_once_a_real_contact_is_configured(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        monkeypatch.setattr("wingdex_pipeline.http.is_placeholder_contact", lambda: False)
        RateLimitedSession()
        err = capsys.readouterr().err
        assert "still the placeholder" not in err

    def test_an_unreadable_contact_config_is_treated_as_a_placeholder_not_a_crash(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        from wingdex_pipeline.contact_config import ContactConfigError

        def _raise() -> bool:
            raise ContactConfigError("simulated: config/contact.json unreadable")

        monkeypatch.setattr("wingdex_pipeline.http.is_placeholder_contact", _raise)
        RateLimitedSession()  # must not raise
        err = capsys.readouterr().err
        assert "still the placeholder" in err


class TestUserAgentProjectSlug:
    """Two-brand-config task (2027-01-01): the User-Agent's product
    token used to be the hardcoded literal "wingdex-fan-analytics" --
    it now derives from config/leagues.json's project_slug
    (league_config.py's project_slug(), via http.py's own
    _project_slug_or_fallback), same "honest, config-driven, never a
    second hardcoded literal" pattern as the contact URL above.
    """

    def test_build_user_agent_derives_the_product_token_from_project_slug(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from wingdex_pipeline import http

        monkeypatch.setattr(http, "_league_project_slug", lambda: "testslug")
        ua = http._build_user_agent()
        assert ua.startswith("testslug-fan-analytics/0.1")

    def test_an_unreadable_leagues_config_falls_back_rather_than_crashing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from wingdex_pipeline import http

        def _raise() -> str:
            raise KeyError("simulated: config/leagues.json missing project_slug")

        monkeypatch.setattr(http, "_league_project_slug", _raise)
        ua = http._build_user_agent()  # must not raise
        assert ua.startswith(f"{http._FALLBACK_PROJECT_SLUG}-fan-analytics/0.1")
