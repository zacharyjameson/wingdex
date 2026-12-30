"""Integration tests for ingest.py's NHL shift-ingestion orchestration
(`ingest_team_shifts`): the shift-chart API only (NHL-shift-retry task,
2026-12-30 -- the legacy HTML-report fallback this module once had is
confirmed dead and REMOVED from this retry path entirely, see
ingest.py's own docstring), fail-closed reconciliation, idempotency.
Entirely synthetic, self-consistent fixtures via a hand-built stub
source -- no real network, and no need to force two unrelated real
games to reconcile against each other (the real-data parsing itself is
already covered against real fixtures in test_nhl_parsing.py).
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import requests

from wingdex_pipeline.ingest import games_awaiting_shift_data, ingest_team_shifts
from wingdex_pipeline.io_paths import game_file_path, shifts_file_path
from wingdex_pipeline.sources.nhl import FetchedShiftChart

GAME_ID = 9001
TEAM = "DET"
OPPONENT = "OPP"


def _write_game_doc(tmp_data_dir: Path, *, skaters: list[dict], goalies: list[dict]) -> None:
    path = game_file_path("nhl", TEAM, GAME_ID)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "league": "nhl",
        "season": "20262027",
        "game_id": GAME_ID,
        "game_date": "2026-12-01",
        "team": TEAM,
        "opponent": OPPONENT,
        "home_away": "home",
        "source_endpoint": "x",
        "fetched_at": "2026-12-01T00:00:00Z",
        "raw_response_hash": "0" * 64,
        "skaters": skaters,
        "goalies": goalies,
    }
    with path.open("w", encoding="utf-8") as f:
        json.dump(doc, f)


def _schedule() -> dict:
    return {
        "currentSeason": "20262027",
        "games": [
            {
                "id": GAME_ID,
                "gameDate": "2026-12-01",
                "gameState": "OFF",
                "gameType": 2,
            }
        ],
    }


def _chart_row(*, player_id: int, team: str, start: str, end: str, period: int = 1) -> dict:
    return {
        "gameId": GAME_ID,
        "playerId": player_id,
        "teamAbbrev": team,
        "period": period,
        "startTime": start,
        "endTime": end,
        "typeCode": 517,
    }


class _StubSource:
    """Deliberately has NO `get_html_shift_report` method at all (unlike
    before this task) -- if `ingest_team_shifts` ever tried to call it,
    this would raise a loud `AttributeError` rather than silently doing
    the old fallback, which is exactly the confirmation this task's
    removal needs: not just "the tests don't exercise the HTML path
    anymore" but "the code genuinely cannot reach it."
    """

    def __init__(self, *, chart_rows: list[dict]):
        self._chart_rows = chart_rows

    def get_team_schedule_season(self, team: str) -> dict:
        return _schedule()

    def get_shift_chart(self, game_id: int) -> FetchedShiftChart:
        return FetchedShiftChart(rows=self._chart_rows, raw_bytes=b"{}", source_endpoint="chart-url")


class TestIngestTeamShiftsViaApi:
    def test_api_rows_are_used_when_present(self, tmp_data_dir: Path) -> None:
        _write_game_doc(
            tmp_data_dir,
            skaters=[{"player_id": 1, "sweater_number": 10, "toi_seconds": 600}],
            goalies=[],
        )
        rows = [
            _chart_row(player_id=1, team=TEAM, start="0:00", end="10:00"),
            _chart_row(player_id=2, team=OPPONENT, start="0:00", end="10:00"),
        ]
        source = _StubSource(chart_rows=rows)
        result = ingest_team_shifts(source, team=TEAM)
        assert result.written_game_ids == [GAME_ID]
        assert result.shiftchart_source_game_ids == [GAME_ID]

        path = shifts_file_path("nhl", TEAM, GAME_ID)
        with path.open() as f:
            doc = json.load(f)
        assert doc["source"] == "shiftchart_api"
        assert doc["reconciliation_max_diff_seconds"] == 0
        assert len(doc["shifts"]) == 2

    def test_second_run_skips_already_written_game(self, tmp_data_dir: Path) -> None:
        _write_game_doc(
            tmp_data_dir,
            skaters=[{"player_id": 1, "sweater_number": 10, "toi_seconds": 600}],
            goalies=[],
        )
        rows = [_chart_row(player_id=1, team=TEAM, start="0:00", end="10:00")]
        source = _StubSource(chart_rows=rows)
        ingest_team_shifts(source, team=TEAM)
        result = ingest_team_shifts(source, team=TEAM)
        assert result.written_game_ids == []
        assert result.skipped_game_ids == [GAME_ID]

    def test_reconciliation_failure_marks_unavailable_not_written(self, tmp_data_dir: Path) -> None:
        _write_game_doc(
            tmp_data_dir,
            skaters=[{"player_id": 1, "sweater_number": 10, "toi_seconds": 600}],
            goalies=[],
        )
        # Real boxscore TOI is 600s; the shift-chart row only accounts
        # for 60s -- a real mismatch, must be rejected, not published.
        rows = [_chart_row(player_id=1, team=TEAM, start="0:00", end="1:00")]
        source = _StubSource(chart_rows=rows)
        result = ingest_team_shifts(source, team=TEAM)
        assert result.written_game_ids == []
        assert result.unavailable_game_ids == [GAME_ID]
        assert not shifts_file_path("nhl", TEAM, GAME_ID).exists()


class TestIngestTeamShiftsNoHtmlFallback:
    """NHL-shift-retry task (2026-12-30): confirms the removal is real,
    not just "untested" -- empty API rows now go straight to
    unavailable, with NO second fetch attempted at all (see
    `_StubSource`'s own docstring: it has no `get_html_shift_report`
    method, so any attempt to call it would raise `AttributeError`
    rather than silently falling back).
    """

    def test_empty_api_rows_mark_unavailable_with_no_fallback_attempted(self, tmp_data_dir: Path) -> None:
        _write_game_doc(
            tmp_data_dir,
            skaters=[{"player_id": 1, "sweater_number": 8, "toi_seconds": 600}],
            goalies=[],
        )
        source = _StubSource(chart_rows=[])
        result = ingest_team_shifts(source, team=TEAM)
        assert result.written_game_ids == []
        assert result.unavailable_game_ids == [GAME_ID]
        assert result.shiftchart_source_game_ids == []
        assert not shifts_file_path("nhl", TEAM, GAME_ID).exists()

    def test_a_later_run_can_still_succeed_once_the_api_catches_up(self, tmp_data_dir: Path) -> None:
        # The whole point of marking unavailable rather than crashing:
        # once the shift-chart API actually publishes real rows for
        # this game (even on a later run against the same source
        # object), it's written normally -- the "will retry on a later
        # run" promise in ingest.py's own docstring holds without a
        # fallback.
        _write_game_doc(
            tmp_data_dir,
            skaters=[{"player_id": 1, "sweater_number": 8, "toi_seconds": 600}],
            goalies=[],
        )
        source = _StubSource(chart_rows=[])
        first = ingest_team_shifts(source, team=TEAM)
        assert first.unavailable_game_ids == [GAME_ID]

        source._chart_rows = [_chart_row(player_id=1, team=TEAM, start="0:00", end="10:00")]
        second = ingest_team_shifts(source, team=TEAM)
        assert second.written_game_ids == [GAME_ID]
        assert second.shiftchart_source_game_ids == [GAME_ID]


class TestIngestTeamShiftsHttpErrors:
    def test_connection_error_on_shift_chart_marks_unavailable_not_crash(self, tmp_data_dir: Path) -> None:
        _write_game_doc(
            tmp_data_dir,
            skaters=[{"player_id": 1, "sweater_number": 8, "toi_seconds": 600}],
            goalies=[],
        )

        class _FlakySource(_StubSource):
            def get_shift_chart(self, game_id: int):
                raise requests.ConnectionError("simulated network failure")

        source = _FlakySource(chart_rows=[])
        result = ingest_team_shifts(source, team=TEAM)
        assert result.written_game_ids == []
        assert result.unavailable_game_ids == [GAME_ID]


class TestIngestTeamShiftsMissingBaseDocument:
    def test_skipped_entirely_when_no_base_game_document_exists(self, tmp_data_dir: Path) -> None:
        # No _write_game_doc call -- simulates running shifts before
        # ingest_team_games has ever written this game's base document.
        source = _StubSource(chart_rows=[])
        result = ingest_team_shifts(source, team=TEAM)
        assert result.written_game_ids == []
        assert result.skipped_game_ids == []
        assert result.unavailable_game_ids == []


# --- Bounded retry (game-gated-refresh task, 2026-12-30) ---
#
# The shift-chart API's real ~3-4 week publication lag means a game
# "awaiting shift data" is a long-lived, expected state -- these tests
# cover max_games_per_run (oldest-first draining of a backlog) and
# max_age_days (permanent give-up), independent of the already-covered
# API/HTML/reconciliation behavior above.

_MULTI_GAME_IDS = [9001, 9002, 9003]
_MULTI_GAME_DATES = {9001: "2026-11-01", 9002: "2026-11-10", 9003: "2026-11-20"}


def _write_multi_game_docs(ids: list[int]) -> None:
    for game_id in ids:
        path = game_file_path("nhl", TEAM, game_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = {
            "league": "nhl",
            "season": "20262027",
            "game_id": game_id,
            "game_date": _MULTI_GAME_DATES[game_id],
            "team": TEAM,
            "opponent": OPPONENT,
            "home_away": "home",
            "source_endpoint": "x",
            "fetched_at": "2026-12-01T00:00:00Z",
            "raw_response_hash": "0" * 64,
            "skaters": [{"player_id": 1, "sweater_number": 10, "toi_seconds": 600}],
            "goalies": [],
        }
        with path.open("w", encoding="utf-8") as f:
            json.dump(doc, f)


class _MultiGameStubSource:
    """Like _StubSource, but serves a multi-game schedule (oldest-first,
    per _MULTI_GAME_DATES) and a reconciling shift-chart row for every
    game -- each would succeed if attempted, so these tests isolate the
    retry-bound logic itself rather than any API/reconciliation path.
    """

    def __init__(self, game_ids: list[int]):
        self._game_ids = game_ids

    def get_team_schedule_season(self, team: str) -> dict:
        return {
            "currentSeason": "20262027",
            "games": [
                {"id": gid, "gameDate": _MULTI_GAME_DATES[gid], "gameState": "OFF", "gameType": 2}
                for gid in self._game_ids
            ],
        }

    def get_shift_chart(self, game_id: int) -> FetchedShiftChart:
        return FetchedShiftChart(
            rows=[_chart_row(player_id=1, team=TEAM, start="0:00", end="10:00")],
            raw_bytes=b"{}",
            source_endpoint="chart-url",
        )


class TestGamesAwaitingShiftData:
    """Direct unit coverage of the helper the gate check in cli.py reuses
    (game-gated-refresh task, 2026-12-30) -- see TestIngestTeamShiftsBoundedRetry
    below for its effect inside ingest_team_shifts itself."""

    def test_no_awaiting_games_when_everything_already_has_shifts(self, tmp_data_dir: Path) -> None:
        _write_multi_game_docs(_MULTI_GAME_IDS)
        for game_id in _MULTI_GAME_IDS:
            path = shifts_file_path("nhl", TEAM, game_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}")
        finished = [{"id": gid, "gameDate": _MULTI_GAME_DATES[gid]} for gid in _MULTI_GAME_IDS]
        eligible, given_up = games_awaiting_shift_data("nhl", TEAM, finished)
        assert eligible == []
        assert given_up == []

    def test_a_game_with_no_base_document_is_neither_eligible_nor_given_up(self, tmp_data_dir: Path) -> None:
        # No _write_multi_game_docs call -- ingest_team_games hasn't
        # written any base document for these ids yet.
        finished = [{"id": gid, "gameDate": _MULTI_GAME_DATES[gid]} for gid in _MULTI_GAME_IDS]
        eligible, given_up = games_awaiting_shift_data(
            "nhl", TEAM, finished, max_age_days=1, now=date(2027, 1, 1)
        )
        assert eligible == []
        assert given_up == []

    def test_oldest_first_ordering_and_age_split(self, tmp_data_dir: Path) -> None:
        _write_multi_game_docs(_MULTI_GAME_IDS)
        finished = [{"id": gid, "gameDate": _MULTI_GAME_DATES[gid]} for gid in _MULTI_GAME_IDS]
        eligible, given_up = games_awaiting_shift_data(
            "nhl", TEAM, finished, max_age_days=35, now=date(2026, 12, 11)
        )
        assert [g["id"] for g in eligible] == [9002, 9003]
        assert given_up == [9001]


class TestIngestTeamShiftsBoundedRetry:
    def test_unbounded_by_default_attempts_every_awaiting_game(self, tmp_data_dir: Path) -> None:
        _write_multi_game_docs(_MULTI_GAME_IDS)
        source = _MultiGameStubSource(_MULTI_GAME_IDS)
        result = ingest_team_shifts(source, team=TEAM)
        assert result.written_game_ids == _MULTI_GAME_IDS
        assert result.deferred_game_ids == []
        assert result.given_up_game_ids == []

    def test_max_games_per_run_attempts_oldest_first_and_defers_the_rest(self, tmp_data_dir: Path) -> None:
        _write_multi_game_docs(_MULTI_GAME_IDS)
        source = _MultiGameStubSource(_MULTI_GAME_IDS)
        result = ingest_team_shifts(source, team=TEAM, max_games_per_run=2)
        assert result.written_game_ids == [9001, 9002]
        assert result.deferred_game_ids == [9003]
        assert result.given_up_game_ids == []

    def test_a_second_run_drains_the_deferred_backlog(self, tmp_data_dir: Path) -> None:
        _write_multi_game_docs(_MULTI_GAME_IDS)
        source = _MultiGameStubSource(_MULTI_GAME_IDS)
        ingest_team_shifts(source, team=TEAM, max_games_per_run=2)
        result = ingest_team_shifts(source, team=TEAM, max_games_per_run=2)
        assert result.written_game_ids == [9003]
        assert result.skipped_game_ids == [9001, 9002]
        assert result.deferred_game_ids == []

    def test_max_age_days_gives_up_on_a_stale_awaiting_game(self, tmp_data_dir: Path) -> None:
        _write_multi_game_docs(_MULTI_GAME_IDS)
        source = _MultiGameStubSource(_MULTI_GAME_IDS)
        # "now" is 40 days after game 9001 (2026-11-01 + 40d = 2026-12-11),
        # 31 days after 9002, 21 days after 9003 -- a 35-day max_age_days
        # should give up on 9001 only.
        result = ingest_team_shifts(source, team=TEAM, max_age_days=35, now=date(2026, 12, 11))
        assert result.given_up_game_ids == [9001]
        assert result.written_game_ids == [9002, 9003]
        assert result.deferred_game_ids == []

    def test_given_up_games_are_excluded_before_the_per_run_cap_is_applied(self, tmp_data_dir: Path) -> None:
        _write_multi_game_docs(_MULTI_GAME_IDS)
        source = _MultiGameStubSource(_MULTI_GAME_IDS)
        result = ingest_team_shifts(
            source, team=TEAM, max_games_per_run=1, max_age_days=35, now=date(2026, 12, 11)
        )
        assert result.given_up_game_ids == [9001]
        # 9001 is given up, not merely skipped past by the cap -- the one
        # call this run's cap allows goes to the next-oldest eligible
        # game (9002), not wasted retrying a game that's already given up.
        assert result.written_game_ids == [9002]
        assert result.deferred_game_ids == [9003]
