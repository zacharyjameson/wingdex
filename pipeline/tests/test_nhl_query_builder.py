from __future__ import annotations

from wingdex_pipeline.sources.nhl import build_league_stats_page_url, build_name_filtered_career_url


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


class TestBuildNameFilteredCareerUrl:
    """Golden tests: both URLs below are byte-for-byte what round 3's
    live isolation probe actually sent and got a real 200 back for (see
    docs/DATA-SOURCES.md 1.9.3) -- Lucas Raymond (skater/summary) and
    John Gibson (goalie/summary), both with our real production season
    bounds (prior seasons only: 19171918-20252026, excluding the
    in-progress 20262027 season). If either of these ever fails after a
    code change, that change altered the one thing we have direct, live
    confirmation of for this shape.
    """

    SKATER_CONFIRMED_WORKING_URL = (
        "https://api.nhle.com/stats/rest/en/skater/summary?"
        "isAggregate=true&isGame=false&"
        "sort=%5B%7B%22property%22%3A%22points%22%2C%22direction%22%3A%22DESC%22%7D%2C"
        "%7B%22property%22%3A%22goals%22%2C%22direction%22%3A%22DESC%22%7D%2C"
        "%7B%22property%22%3A%22assists%22%2C%22direction%22%3A%22DESC%22%7D%2C"
        "%7B%22property%22%3A%22playerId%22%2C%22direction%22%3A%22ASC%22%7D%5D&"
        "start=0&limit=50&"
        "cayenneExp=gameTypeId%3D2%20and%20seasonId%3C%3D20252026%20and%20"
        "seasonId%3E%3D19171918%20and%20skaterFullName%20likeIgnoreCase%20"
        "%22%25Lucas%20Raymond%25%22"
    )
    GOALIE_CONFIRMED_WORKING_URL = (
        "https://api.nhle.com/stats/rest/en/goalie/summary?"
        "isAggregate=true&isGame=false&"
        "sort=%5B%7B%22property%22%3A%22wins%22%2C%22direction%22%3A%22DESC%22%7D%2C"
        "%7B%22property%22%3A%22playerId%22%2C%22direction%22%3A%22ASC%22%7D%5D&"
        "start=0&limit=50&"
        "cayenneExp=gameTypeId%3D2%20and%20goalieFullName%20likeIgnoreCase%20"
        "%22%25John%20Gibson%25%22%20and%20seasonId%3C%3D20252026%20and%20"
        "seasonId%3E%3D19171918"
    )

    def test_skater_shape_matches_the_confirmed_working_request_exactly(self) -> None:
        url = build_name_filtered_career_url(
            "skater/summary",
            name_field="skaterFullName",
            name="Lucas Raymond",
            season_lo="19171918",
            season_hi="20252026",
        )
        assert url == self.SKATER_CONFIRMED_WORKING_URL

    def test_goalie_shape_matches_the_confirmed_working_request_exactly(self) -> None:
        url = build_name_filtered_career_url(
            "goalie/summary",
            name_field="goalieFullName",
            name="John Gibson",
            season_lo="19171918",
            season_hi="20252026",
        )
        assert url == self.GOALIE_CONFIRMED_WORKING_URL

    def test_skater_clause_order_is_gametype_season_name(self) -> None:
        # Alphabetical: gameTypeId < seasonId < skaterFullName.
        url = build_name_filtered_career_url(
            "skater/summary", name_field="skaterFullName", name="X", season_lo="1", season_hi="2"
        )
        decoded = url.split("cayenneExp=", 1)[1]
        for marker in ("gameTypeId%3D", "seasonId%3C", "seasonId%3E", "skaterFullName"):
            assert marker in decoded
        assert decoded.index("gameTypeId%3D") < decoded.index("seasonId%3C")
        assert decoded.index("seasonId%3C") < decoded.index("seasonId%3E")
        assert decoded.index("seasonId%3E") < decoded.index("skaterFullName")

    def test_goalie_clause_order_is_gametype_name_season(self) -> None:
        # Alphabetical: gameTypeId < goalieFullName < seasonId.
        url = build_name_filtered_career_url(
            "goalie/summary", name_field="goalieFullName", name="X", season_lo="1", season_hi="2"
        )
        decoded = url.split("cayenneExp=", 1)[1]
        assert decoded.index("gameTypeId%3D") < decoded.index("goalieFullName")
        assert decoded.index("goalieFullName") < decoded.index("seasonId%3C")
        assert decoded.index("seasonId%3C") < decoded.index("seasonId%3E")

    def test_uses_like_ignore_case_wildcard_not_exact_equality(self) -> None:
        # The confirmed-working operator (docs/DATA-SOURCES.md 1.9.3) --
        # a bare "=" for a text field was rejected live with 400 (VALUE).
        url = build_name_filtered_career_url(
            "skater/summary", name_field="skaterFullName", name="Dach", season_lo="1", season_hi="2"
        )
        decoded = url.split("cayenneExp=", 1)[1]
        assert "likeIgnoreCase" in decoded
        assert "%25" in decoded  # the wildcard "%", percent-encoded

    def test_is_aggregate_true_not_false(self) -> None:
        url = build_name_filtered_career_url(
            "skater/summary", name_field="skaterFullName", name="Dach", season_lo="1", season_hi="2"
        )
        assert "isAggregate=true" in url
