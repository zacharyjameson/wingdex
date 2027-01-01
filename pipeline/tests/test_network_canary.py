"""Tests for cli.py's `network_canary` -- the reachability probe behind
`scripts/refresh.sh --canary` (see docs/OPERATIONS.md). Offline, no real
network: patches `requests.Session.get` at the class level (network_canary
builds its own RateLimitedSession internally, so there's no instance to
hand a fake session to the way test_http.py does).
"""

from __future__ import annotations

import json
from typing import Any

import pytest
import requests

from wingdex_pipeline import cli


class FakeResponse:
    def __init__(self, status_code: int = 200, json_data: Any = None) -> None:
        self.status_code = status_code
        self._json_data = json_data if json_data is not None else {"ok": True}
        self.content = b"{}"
        self.headers: dict[str, str] = {}
        self.text = "()"

    def json(self) -> Any:
        return self._json_data

    def raise_for_status(self) -> None:
        if 400 <= self.status_code < 600:
            raise requests.HTTPError(f"{self.status_code} error", response=self)  # type: ignore[arg-type]


class _CallCounter:
    def __init__(self, responder: Any) -> None:
        self.calls = 0
        self._responder = responder

    def __call__(self, *_args: Any, **_kwargs: Any) -> Any:
        self.calls += 1
        result = self._responder(self.calls)
        if isinstance(result, Exception):
            raise result
        return result


def _patch_get(monkeypatch: pytest.MonkeyPatch, responder: Any) -> _CallCounter:
    counter = _CallCounter(responder)
    monkeypatch.setattr(requests.Session, "get", lambda self, *a, **k: counter(*a, **k))
    monkeypatch.setattr("time.sleep", lambda *_: None)
    return counter


class TestNetworkCanarySuccess:
    def test_nhl_success_exits_zero_one_call(self, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
        counter = _patch_get(monkeypatch, lambda _n: FakeResponse(200, {"games": []}))
        rc = cli.network_canary(league="nhl", team="DET")
        assert rc == 0
        assert counter.calls == 1
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is True
        assert out["http_status"] == 200
        assert out["league"] == "nhl"
        assert out["user_agent"]  # exact UA string is present, not blank

    def test_pwhl_success_exits_zero_one_call(self, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
        payload = '({"SiteKit": {"Scorebar": []}})'

        class _PwhlResp(FakeResponse):
            def __init__(self) -> None:
                super().__init__(200)
                self.text = payload

        counter = _patch_get(monkeypatch, lambda _n: _PwhlResp())
        rc = cli.network_canary(league="pwhl", team="DET")
        assert rc == 0
        assert counter.calls == 1
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is True
        assert out["league"] == "pwhl"


class TestNetworkCanaryBlocked:
    def test_403_reported_and_never_retried(self, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
        counter = _patch_get(monkeypatch, lambda _n: FakeResponse(403))
        rc = cli.network_canary(league="nhl", team="DET")
        assert rc == 1
        assert counter.calls == 1, "a block must cost exactly one request, never retried"
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is False
        assert out["http_status"] == 403

    def test_429_also_never_retried(self, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
        # 429 IS normally retryable (see RETRYABLE_STATUS_CODES) -- the
        # canary's own max_retries=0 must still cap this at one call.
        counter = _patch_get(monkeypatch, lambda _n: FakeResponse(429))
        rc = cli.network_canary(league="nhl", team="DET")
        assert rc == 1
        assert counter.calls == 1
        out = json.loads(capsys.readouterr().out)
        assert out["http_status"] == 429

    def test_503_also_never_retried(self, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
        counter = _patch_get(monkeypatch, lambda _n: FakeResponse(503))
        rc = cli.network_canary(league="pwhl", team="DET")
        assert rc == 1
        assert counter.calls == 1


class TestNetworkCanaryUnreachable:
    def test_connection_error_reports_no_status(self, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
        counter = _patch_get(monkeypatch, lambda _n: requests.ConnectionError("boom"))
        rc = cli.network_canary(league="nhl", team="DET")
        assert rc == 2
        assert counter.calls == 1
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is False
        assert out["http_status"] is None
        assert "boom" in out["error"] or "ConnectionError" in out["error"]

    def test_timeout_reports_no_status(self, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
        counter = _patch_get(monkeypatch, lambda _n: requests.Timeout("too slow"))
        rc = cli.network_canary(league="pwhl", team="DET")
        assert rc == 2
        assert counter.calls == 1


class TestNetworkCanaryBadLeague:
    def test_unknown_league_makes_zero_calls(self, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
        counter = _patch_get(monkeypatch, lambda _n: FakeResponse(200))
        rc = cli.network_canary(league="ahl", team="DET")
        assert rc == 2
        assert counter.calls == 0
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is False
