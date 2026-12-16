from __future__ import annotations

from wingdex_pipeline.sources.nhl import paginate


def test_collects_all_pages_until_total_reached() -> None:
    # Synthetic pages (not real API data) purely to exercise the loop
    # logic: 3 pages of 2 rows each, total 5 (last page partial).
    pages = [
        {"total": 5, "data": [{"id": 1}, {"id": 2}]},
        {"total": 5, "data": [{"id": 3}, {"id": 4}]},
        {"total": 5, "data": [{"id": 5}]},
    ]
    calls: list[int] = []

    def fetch_page(start: int) -> dict:
        calls.append(start)
        return pages[len(calls) - 1]

    rows = paginate(fetch_page, page_size=2)
    assert [r["id"] for r in rows] == [1, 2, 3, 4, 5]
    assert calls == [0, 2, 4]


def test_single_page_when_total_fits() -> None:
    def fetch_page(start: int) -> dict:
        assert start == 0
        return {"total": 3, "data": [{"id": 1}, {"id": 2}, {"id": 3}]}

    rows = paginate(fetch_page, page_size=100)
    assert len(rows) == 3


def test_empty_total_returns_empty_list() -> None:
    def fetch_page(start: int) -> dict:
        return {"total": 0, "data": []}

    assert paginate(fetch_page) == []


def test_stops_on_unexpectedly_empty_page_instead_of_looping_forever() -> None:
    # Defensive case: an unofficial API claims more rows exist than it
    # actually returns. Must not spin forever re-requesting start=0.
    def fetch_page(start: int) -> dict:
        return {"total": 1000, "data": []}

    assert paginate(fetch_page) == []
