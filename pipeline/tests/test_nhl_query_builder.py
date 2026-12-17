from __future__ import annotations

from wingdex_pipeline.sources.nhl import build_league_stats_page_url, build_player_stats_url


class TestBuildLeagueStatsPageUrl:
    """Golden test: the builder must reproduce, byte-for-byte, the exact
    request confirmed live on 2026-12-17 (see docs/DATA-SOURCES.md 1.9)
    -- captured from nhl.com's own stats pages, decoded by the owner,
    and replayed live via a hand-built (not `requests`-params-encoded)
    URL. If this test ever fails after a code change, that change
    altered the one thing we have direct, live-confirmed proof of.
    """

    CONFIRMED_WORKING_URL = (
        "https://api.nhle.com/stats/rest/en/skater/summary?"
        "isAggregate=false&isGame=false&"
        "sort=%5B%7B%22property%22%3A%22points%22%2C%22direction%22%3A%22DESC%22%7D%2C"
        "%7B%22property%22%3A%22goals%22%2C%22direction%22%3A%22DESC%22%7D%2C"
        "%7B%22property%22%3A%22assists%22%2C%22direction%22%3A%22DESC%22%7D%2C"
        "%7B%22property%22%3A%22playerId%22%2C%22direction%22%3A%22ASC%22%7D%5D&"
        "start=0&limit=50&"
        "cayenneExp=gameTypeId%3D2%20and%20seasonId%3C%3D20262027%20and%20seasonId%3E%3D20262027"
    )

    def test_matches_the_confirmed_working_request_exactly(self) -> None:
        url = build_league_stats_page_url("skater/summary", "20262027", start=0, limit=50)
        assert url == self.CONFIRMED_WORKING_URL

    def test_spaces_are_percent_encoded_not_plus_encoded(self) -> None:
        # The actual root cause (see docs/DATA-SOURCES.md 1.9): requests'
        # params= encodes a space as '+'; this backend requires '%20'.
        # Pin this down directly, not just via the golden string above,
        # so a future refactor that happens to preserve the golden URL
        # by coincidence can't silently reintroduce '+' elsewhere.
        url = build_league_stats_page_url("skater/summary", "20262027", start=0)
        assert "+" not in url
        assert "%20" in url

    def test_sort_json_has_no_spaces(self) -> None:
        url = build_league_stats_page_url("skater/summary", "20262027", start=0)
        # The compact (no-space) JSON separators -- a space-containing
        # JSON would itself contain '%20' sequences inside the sort
        # value too, so this is checked on the decoded JSON text, not
        # just "is %20 absent from the whole URL" (which the cayenneExp
        # clause already guarantees is false).
        import json
        from urllib.parse import unquote

        sort_param = url.split("sort=", 1)[1].split("&", 1)[0]
        decoded = unquote(sort_param)
        assert " " not in decoded
        assert json.loads(decoded)[0] == {"property": "points", "direction": "DESC"}

    def test_cayenne_exp_uses_season_range_not_equality(self) -> None:
        url = build_league_stats_page_url("goalie/summary", "20252026", start=0)
        assert "seasonId<=20252026" in url.replace("%3C%3D", "<=").replace("%3D", "=")

    def test_playerid_is_the_final_sort_tiebreaker_for_every_report(self) -> None:
        from wingdex_pipeline.sources.nhl import LEAGUE_SORT_KEYS

        for report, keys in LEAGUE_SORT_KEYS.items():
            assert keys[-1] == {"property": "playerId", "direction": "ASC"}, report


class TestBuildPlayerStatsUrl:
    """UNCONFIRMED as of 2026-12-17 (see docs/DATA-SOURCES.md 1.9 and
    build_player_stats_url's own docstring) -- this pins down the
    CURRENT shape (so a future change is deliberate, not accidental),
    not a live-confirmed contract the way the league-wide builder's
    golden test above is.
    """

    def test_current_shape_has_no_season_filter(self) -> None:
        # A seasonId range alongside playerId was tried (both clause
        # orders) and confirmed to fail live -- this asserts we didn't
        # silently reintroduce it in the cayenneExp (sort-by-seasonId,
        # unrelated and unaffected, is expected and fine).
        url = build_player_stats_url("skater/summary", 8481523)
        cayenne_exp = url.split("cayenneExp=", 1)[1]
        assert "seasonId" not in cayenne_exp

    def test_current_shape_uses_percent_encoding_not_plus(self) -> None:
        url = build_player_stats_url("skater/summary", 8481523)
        assert "+" not in url
        assert "%20" in url

    def test_current_shape_filters_by_player_and_game_type(self) -> None:
        url = build_player_stats_url("goalie/summary", 8480193)
        decoded = url.replace("%3D", "=").replace("%20", " ")
        assert "playerId=8480193" in decoded
        assert "gameTypeId=2" in decoded
