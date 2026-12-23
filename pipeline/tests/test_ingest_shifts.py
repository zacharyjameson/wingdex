"""Integration tests for ingest.py's NHL shift-ingestion orchestration
(`ingest_team_shifts`): API-first with an HTML-report fallback,
fail-closed reconciliation, idempotency. Entirely synthetic, self-
consistent fixtures via a hand-built stub source -- no real network,
and no need to force two unrelated real games to reconcile against
each other (the real-data parsing itself is already covered against
real fixtures in test_nhl_parsing.py).
"""

from __future__ import annotations

import json
from pathlib import Path

import requests

from wingdex_pipeline.ingest import ingest_team_shifts
from wingdex_pipeline.io_paths import game_file_path, shifts_file_path
from wingdex_pipeline.sources.nhl import FetchedHtmlShiftReport, FetchedShiftChart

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
    def __init__(self, *, chart_rows: list[dict], html_reports: dict[tuple[int, str], str] | None = None):
        self._chart_rows = chart_rows
        self._html_reports = html_reports or {}

    def get_team_schedule_season(self, team: str) -> dict:
        return _schedule()

    def get_shift_chart(self, game_id: int) -> FetchedShiftChart:
        return FetchedShiftChart(rows=self._chart_rows, raw_bytes=b"{}", source_endpoint="chart-url")

    def get_html_shift_report(self, game_id: int, *, season: str, side: str) -> FetchedHtmlShiftReport:
        html = self._html_reports[(game_id, side)]
        return FetchedHtmlShiftReport(
            html=html, raw_bytes=html.encode(), source_endpoint=f"html-{side}-url"
        )


def _html_player_block(jersey: int, last: str, first: str, *, shifts: list[tuple[int, str, str, str]]) -> str:
    header = (
        "<td>Shift #</td><td>Per</td><td>Start of Shift</td>"
        "<td>End of Shift</td><td>Duration</td><td>Event</td>"
    )
    rows = "".join(
        f"<td>{num}</td><td>{period}</td><td>{start} / 0:00</td>"
        f"<td>{end} / 0:00</td><td>{dur}</td><td>&nbsp;</td>"
        for num, (period, start, end, dur) in enumerate(shifts, start=1)
    )
    return f"<td>{jersey} {last}, {first}</td>{header}{rows}"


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
        assert result.html_report_source_game_ids == []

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


class TestIngestTeamShiftsViaHtmlFallback:
    def test_empty_api_rows_fall_back_to_html_report(self, tmp_data_dir: Path) -> None:
        _write_game_doc(
            tmp_data_dir,
            skaters=[{"player_id": 1, "sweater_number": 8, "toi_seconds": 600}],
            goalies=[],
        )
        home_html = _html_player_block(8, "CHIAROT", "BEN", shifts=[(1, "0:00", "10:00", "10:00")])
        visitor_html = _html_player_block(
            99, "OPPONENT", "PLAYER", shifts=[(1, "0:00", "10:00", "10:00")]
        )
        source = _StubSource(
            chart_rows=[],
            html_reports={
                (GAME_ID, "home"): home_html,
                (GAME_ID, "visitor"): visitor_html,
            },
        )
        result = ingest_team_shifts(source, team=TEAM)
        assert result.written_game_ids == [GAME_ID]
        assert result.html_report_source_game_ids == [GAME_ID]
        assert result.shiftchart_source_game_ids == []

        path = shifts_file_path("nhl", TEAM, GAME_ID)
        with path.open() as f:
            doc = json.load(f)
        assert doc["source"] == "html_report"
        tracked = [s for s in doc["shifts"] if s["is_tracked_team"]]
        opponent = [s for s in doc["shifts"] if not s["is_tracked_team"]]
        assert tracked and tracked[0]["player_id"] == 1
        assert opponent and opponent[0]["player_id"] is None

    def test_malformed_html_marks_unavailable(self, tmp_data_dir: Path) -> None:
        _write_game_doc(
            tmp_data_dir,
            skaters=[{"player_id": 1, "sweater_number": 8, "toi_seconds": 600}],
            goalies=[],
        )
        source = _StubSource(
            chart_rows=[],
            html_reports={
                (GAME_ID, "home"): "<html><body>nothing here</body></html>",
                (GAME_ID, "visitor"): "<html><body>nothing here either</body></html>",
            },
        )
        result = ingest_team_shifts(source, team=TEAM)
        assert result.written_game_ids == []
        assert result.unavailable_game_ids == [GAME_ID]


class TestIngestTeamShiftsHttpErrors:
    def test_404_on_html_report_marks_unavailable_not_crash(self, tmp_data_dir: Path) -> None:
        # Real finding (live NHL batch, Phase 3 rollout): a specific
        # game's legacy HTML report can 404 even though the API's own
        # rows are empty for it. This must mark only that one game
        # unavailable, never crash the whole ingest run.
        _write_game_doc(
            tmp_data_dir,
            skaters=[{"player_id": 1, "sweater_number": 8, "toi_seconds": 600}],
            goalies=[],
        )

        class _404Source(_StubSource):
            def get_html_shift_report(self, game_id: int, *, season: str, side: str):
                response = requests.Response()
                response.status_code = 404
                raise requests.HTTPError("404 Client Error", response=response)

        source = _404Source(chart_rows=[])
        result = ingest_team_shifts(source, team=TEAM)
        assert result.written_game_ids == []
        assert result.unavailable_game_ids == [GAME_ID]
        assert not shifts_file_path("nhl", TEAM, GAME_ID).exists()

    def test_connection_error_on_shift_chart_marks_unavailable_not_crash(
        self, tmp_data_dir: Path
    ) -> None:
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
