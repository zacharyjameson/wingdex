from __future__ import annotations

import json
from pathlib import Path

from wingdex_pipeline.ingest import ingest_team_games
from wingdex_pipeline.io_paths import team_summary_path
from wingdex_pipeline.metrics.player_metrics import compute_and_write_player_metrics
from wingdex_pipeline.metrics.team_summary import (
    build_team_summary_document,
    compute_and_write_team_summary,
)
from wingdex_pipeline.peers import refresh_league_peers
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.sources.nhl import NHLFixtureSource

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "nhl"


def _skater_row(**overrides) -> dict:
    row = {
        "player_id": 1,
        "name": "Test Skater",
        "team": "DET",
        "position": "C",
        "position_group": "forward",
        "games_played": 20,
        "toi_seconds": 24000,  # 1200s/game
        "goals": 5,
        "assists": 5,
        "points": 10,
        "shots": 50,
        "hits": 20,
        "blocked_shots": 10,
        "giveaways": 15,
        "takeaways": 10,
        "faceoff_win_pct": 0.5,
        "points_per_60": 1.5,
        "shots_per_60": 7.5,
        "hits_per_60": 3.0,
        "blocked_shots_per_60": 1.5,
        "takeaway_giveaway_diff": -5,
    }
    row.update(overrides)
    return row


def _goalie_row(**overrides) -> dict:
    row = {
        "player_id": 100,
        "name": "Test Goalie",
        "team": "DET",
        "games_played": 15,
        "wins": 8,
        "losses": 5,
        "ot_losses": 2,
        "shots_against": 400,
        "saves": 360,
        "goals_against": 40,
        "save_pct": 0.9,
        "gaa": 2.5,
        "shutouts": 1,
        "toi_seconds": 54000,
    }
    row.update(overrides)
    return row


def _player_doc(**overrides) -> dict:
    not_applicable_style = {
        "status": "not_applicable",
        "archetype": None,
        "label": None,
        "axes": {"offense": None, "shots": None, "hits": None, "blocks": None},
        "toi_percentile": None,
        "relative_plus_minus_per_60": None,
    }
    doc = {
        "schema_version": 5,
        "league": "nhl",
        "season": "20262027",
        "player_id": 1,
        "name": "Test Skater",
        "team": "DET",
        "position": "C",
        "position_group": "forward",
        "role": "skater",
        "multi_team_season": False,
        "games_played_season_all_teams": 20,
        "games_played_with_team": 20,
        "meets_min_sample": True,
        "min_sample": {"metric": "skater_toi_seconds", "threshold": 9000, "actual": 24000},
        "last10_window": {
            "games_count": 10,
            "start_date": "2026-11-01",
            "end_date": "2026-12-01",
            "is_full_window": True,
        },
        "generated_at": "2026-12-17T00:00:00+00:00",
        "stats": [],
        "style": {"season": not_applicable_style, "last10": not_applicable_style},
        "headline_form": None,
        "confidence": {
            "season": {"tier": "established", "games_played": 20},
            "last10_style": {"tier": "established", "games_played": 10},
        },
        "streaks": {
            "status": "ok",
            "current_point_streak": {
                "games": 0,
                "goals": 0,
                "assists": 0,
                "points": 0,
                "start_date": None,
            },
            "longest_point_streak": {"games": 0, "start_date": None, "end_date": None},
            "current_pointless_streak": {"games": 0},
        },
    }
    doc.update(overrides)
    return doc


def _streak(*, games=0, goals=0, assists=0, points=0, start_date=None) -> dict:
    """A skater player_doc's `streaks` block with a specific current point
    streak -- pass as the `streaks=` override to `_player_doc` for the
    `TestActivePointStreaks` tests below.
    """
    return {
        "status": "ok",
        "current_point_streak": {
            "games": games,
            "goals": goals,
            "assists": assists,
            "points": points,
            "start_date": start_date,
        },
        "longest_point_streak": {"games": games, "start_date": start_date, "end_date": None},
        "current_pointless_streak": {"games": 0 if games else 1},
    }


_NOT_APPLICABLE_STREAKS = {
    "status": "not_applicable",
    "current_point_streak": None,
    "longest_point_streak": None,
    "current_pointless_streak": None,
}


def _headline_form(
    *,
    stat_key="points_per_60",
    stat_label="Scoring form",
    last10_tag=None,
    season_tag=None,
    last10_basis=None,
    percentile=90.0,
) -> dict:
    def _form(tag, basis=None):
        return {"status": "ok" if tag is None else "ok", "tag": tag, "label": None, "basis": basis}

    return {
        "stat_key": stat_key,
        "stat_label": stat_label,
        "last10": _form(last10_tag, last10_basis),
        "season": _form(season_tag),
    }


def _stat_entry(*, key="points_per_60", headline=True, percentile=90.0) -> dict:
    return {
        "key": key,
        "label": key,
        "category": "production",
        "headline": headline,
        "caveat": None,
        "comparability": None,
        "higher_is_better": True,
        "season_value": 1.5,
        "status": "ranked",
        "percentile": percentile,
    }


class TestSkaterLeaders:
    def test_filters_by_games_floor_and_roster_and_sorts_descending(self) -> None:
        rows = [
            _skater_row(player_id=1, name="A", points=10, games_played=20),
            _skater_row(player_id=2, name="B", points=30, games_played=5),  # below floor
            _skater_row(player_id=3, name="C", points=20, games_played=15),
            _skater_row(player_id=4, name="D", points=99, games_played=20),  # not on roster
        ]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=[_player_doc(player_id=1), _player_doc(player_id=2), _player_doc(player_id=3)],
            skater_peer_doc={"players": rows},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        points = doc["leaders"]["points"]
        assert [e["player_id"] for e in points] == [3, 1]  # B excluded (GP), D excluded (roster)
        assert points[0]["value"] == 20

    def test_top_5_cap(self) -> None:
        rows = [_skater_row(player_id=i, name=str(i), points=i, games_played=20) for i in range(1, 8)]
        docs = [_player_doc(player_id=i) for i in range(1, 8)]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=docs,
            skater_peer_doc={"players": rows},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        assert len(doc["leaders"]["points"]) == 5
        assert [e["value"] for e in doc["leaders"]["points"]] == [7, 6, 5, 4, 3]

    def test_ice_time_is_average_per_game_rounded(self) -> None:
        rows = [_skater_row(player_id=1, toi_seconds=24000, games_played=20)]  # 1200.0/game
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=[_player_doc(player_id=1)],
            skater_peer_doc={"players": rows},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        assert doc["leaders"]["ice_time"][0]["value"] == 1200

    def test_hits_shows_total_and_per_game(self) -> None:
        rows = [_skater_row(player_id=1, hits=23, games_played=20)]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=[_player_doc(player_id=1)],
            skater_peer_doc={"players": rows},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        entry = doc["leaders"]["hits"][0]
        assert entry["value"] == 23
        assert entry["per_game"] == round(23 / 20, 2)


class TestGoalieLeaders:
    def test_every_goalie_who_appeared_shows_no_shots_floor(self) -> None:
        # Removed 2026-12-22 (early-read task): the old shots-against
        # floor no longer hides a low-shots goalie from this list --
        # both show, sorted by save_pct, each with his own
        # confidence_tier badge instead of a hard cutoff.
        rows = [
            _goalie_row(player_id=100, name="Workhorse", shots_against=260, save_pct=0.900, games_played=10),
            _goalie_row(player_id=101, name="OneRelief", shots_against=12, save_pct=0.950, games_played=1),
        ]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=[
                _player_doc(
                    player_id=100,
                    role="goalie",
                    confidence={
                        "season": {"tier": "established", "games_played": 10},
                        "last10_style": {"tier": "not_applicable", "games_played": 0},
                    },
                ),
                _player_doc(
                    player_id=101,
                    role="goalie",
                    confidence={
                        "season": {"tier": "early_read", "games_played": 1},
                        "last10_style": {"tier": "not_applicable", "games_played": 0},
                    },
                ),
            ],
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": rows},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        entries = doc["leaders"]["save_pct"]
        # Sorted by save_pct descending -- OneRelief's higher save_pct
        # puts him first, same ordering rule as before, just no longer
        # gated out of the list entirely.
        assert [e["player_id"] for e in entries] == [101, 100]
        assert entries[0]["confidence_tier"] == "early_read"
        assert entries[1]["confidence_tier"] == "established"
        assert entries[0]["gaa"] == rows[1]["gaa"]

    def test_zero_games_played_goalie_is_excluded(self) -> None:
        rows = [_goalie_row(player_id=100, games_played=0, save_pct=None)]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=[_player_doc(player_id=100, role="goalie")],
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": rows},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        assert doc["leaders"]["save_pct"] == []

    def test_position_is_always_g(self) -> None:
        rows = [_goalie_row(player_id=100, shots_against=300)]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=[_player_doc(player_id=100, role="goalie")],
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": rows},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        assert doc["leaders"]["save_pct"][0]["position"] == "G"


class TestFormHighlights:
    def test_heating_up_reads_last10_on_fire_only(self) -> None:
        docs = [
            _player_doc(player_id=1, name="Hot", headline_form=_headline_form(last10_tag="on_fire")),
            _player_doc(player_id=2, name="Cold", headline_form=_headline_form(last10_tag="ice_cold")),
            _player_doc(player_id=3, name="Neutral", headline_form=_headline_form()),
        ]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=docs,
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        assert [e["name"] for e in doc["form"]["heating_up"]] == ["Hot"]
        assert [e["name"] for e in doc["form"]["cooling_off"]] == ["Cold"]

    def test_heating_up_entry_carries_streak_games_when_basis_is_streak(self) -> None:
        docs = [
            _player_doc(
                player_id=1,
                name="Streaking",
                headline_form=_headline_form(last10_tag="on_fire", last10_basis="streak"),
                streaks=_streak(games=7, points=9),
            ),
            _player_doc(
                player_id=2,
                name="Rate Only",
                headline_form=_headline_form(last10_tag="on_fire", last10_basis="rate"),
                streaks=_streak(games=1, points=1),
            ),
        ]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=docs,
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        by_name = {e["name"]: e for e in doc["form"]["heating_up"]}
        assert by_name["Streaking"]["basis"] == "streak"
        assert by_name["Streaking"]["streak_games"] == 7
        assert by_name["Rate Only"]["basis"] == "rate"
        assert by_name["Rate Only"]["streak_games"] is None

    def test_season_scope_entries_never_carry_streak_games(self) -> None:
        # basis/streak_games are a last10/on_fire-only concept -- a
        # standout_season entry must never pick one up even if the SAME
        # player also happens to have a streak-qualified last10 tag.
        docs = [
            _player_doc(
                player_id=1,
                name="Both",
                headline_form=_headline_form(
                    last10_tag="on_fire", last10_basis="streak", season_tag="on_fire"
                ),
                streaks=_streak(games=6, points=8),
            ),
        ]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=docs,
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        standout = doc["form"]["standout_season"][0]
        assert standout["basis"] is None
        assert standout["streak_games"] is None

    def test_standout_season_and_down_year_read_season_scope(self) -> None:
        docs = [
            _player_doc(player_id=1, name="Standout", headline_form=_headline_form(season_tag="on_fire")),
            _player_doc(player_id=2, name="DownYear", headline_form=_headline_form(season_tag="ice_cold")),
        ]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=docs,
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        assert [e["name"] for e in doc["form"]["standout_season"]] == ["Standout"]
        assert [e["name"] for e in doc["form"]["down_year"]] == ["DownYear"]

    def test_no_qualifying_players_gives_explicit_empty_list_not_omission(self) -> None:
        docs = [_player_doc(player_id=1, headline_form=_headline_form())]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=docs,
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        assert doc["form"] == {"heating_up": [], "cooling_off": [], "standout_season": [], "down_year": []}

    def test_player_with_no_headline_form_is_skipped_not_crashed(self) -> None:
        docs = [_player_doc(player_id=1, headline_form=None)]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=docs,
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        assert doc["form"]["heating_up"] == []

    def test_strength_ordering_uses_headline_stat_season_percentile(self) -> None:
        strong = _player_doc(
            player_id=1,
            name="Strongest",
            headline_form=_headline_form(last10_tag="on_fire"),
            stats=[_stat_entry(percentile=99.0)],
        )
        weak = _player_doc(
            player_id=2,
            name="Weakest",
            headline_form=_headline_form(last10_tag="on_fire"),
            stats=[_stat_entry(percentile=81.0)],
        )
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=[weak, strong],
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        assert [e["name"] for e in doc["form"]["heating_up"]] == ["Strongest", "Weakest"]


class TestSchemaValid:
    def test_built_document_validates(self) -> None:
        docs = [_player_doc(player_id=1, headline_form=_headline_form(last10_tag="on_fire"))]
        rows = [_skater_row(player_id=1)]
        goalie_rows = [_goalie_row(player_id=100)]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=docs,
            skater_peer_doc={"players": rows},
            goalie_peer_doc={"players": goalie_rows},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="2026-12-17T00:00:00+00:00",
            data_source="fixtures",
        )
        validate_document(doc, "team_summary.schema.json")

    def test_data_source_is_written_verbatim_not_inferred(self) -> None:
        docs = [_player_doc(player_id=1, headline_form=_headline_form(last10_tag="on_fire"))]
        rows = [_skater_row(player_id=1)]
        goalie_rows = [_goalie_row(player_id=100)]
        for source in ("live", "fixtures"):
            doc = build_team_summary_document(
                league="nhl",
                team="DET",
                season="20262027",
                player_docs=docs,
                skater_peer_doc={"players": rows},
                goalie_peer_doc={"players": goalie_rows},
                min_games_played_for_leaders=10,
                show_streak_min_games=3,
                generated_at="2026-12-17T00:00:00+00:00",
                data_source=source,
            )
            assert doc["data_source"] == source


class TestComputeAndWriteTeamSummaryIntegration:
    def test_end_to_end_against_fixtures(self, tmp_data_dir: Path) -> None:
        source = NHLFixtureSource(FIXTURE_DIR)
        ingest_result = ingest_team_games(source, team="DET")
        refresh_league_peers(source, season=ingest_result.season)
        # check_completeness=False: these fixtures deliberately pair a
        # one-game games/ directory with real, full-season peer totals
        # for the same players -- see compute_and_write_player_metrics'
        # docstring.
        compute_and_write_player_metrics(
            source=source,
            team="DET",
            season=ingest_result.season,
            data_source="fixtures",
            check_completeness=False,
        )

        document = compute_and_write_team_summary(
            team="DET",
            season=ingest_result.season,
            generated_at="2026-12-17T00:00:00+00:00",
            data_source="fixtures",
        )
        validate_document(document, "team_summary.schema.json")

        path = team_summary_path("nhl", "DET")
        assert path.exists()
        on_disk = json.loads(path.read_text())
        assert on_disk == document

        # Real fixture data: Raymond (30 pts/32 GP) leads points; every
        # form list is empty because only 1 game has ever been ingested
        # (see test_player_metrics.py's Raymond window test) -- an
        # explicit, honest empty result, not a missing key.
        assert document["leaders"]["points"][0]["name"] == "Lucas Raymond"
        assert document["leaders"]["points"][0]["value"] == 30
        assert document["form"] == {
            "heating_up": [],
            "cooling_off": [],
            "standout_season": [],
            "down_year": [],
        }
        # Removed 2026-12-22 (early-read task): the old shots-against
        # floor (250) no longer excludes Postava (39 shots against) --
        # he now shows too, with a non-established confidence_tier
        # badge instead of being hidden outright. Tarasov (367 shots)
        # qualifies at the established tier.
        save_pct_entries = {e["player_id"]: e for e in document["leaders"]["save_pct"]}
        assert 8480193 in save_pct_entries  # Tarasov
        assert save_pct_entries[8480193]["confidence_tier"] == "established"
        assert 8485545 in save_pct_entries  # Postava
        assert save_pct_entries[8485545]["confidence_tier"] != "established"
        # Only 1 game ever ingested (see above) -- no one can have a
        # 3+-game point streak yet, so this list is honestly empty too.
        assert document["active_point_streaks"] == []


class TestActivePointStreaks:
    def test_filters_by_show_streak_min_games_floor(self) -> None:
        docs = [
            _player_doc(player_id=1, name="Below Floor", streaks=_streak(games=2, points=2)),
            _player_doc(player_id=2, name="At Floor", streaks=_streak(games=3, points=3)),
        ]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=docs,
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        names = [e["name"] for e in doc["active_point_streaks"]]
        assert names == ["At Floor"]

    def test_sorted_longest_first_and_capped_at_5(self) -> None:
        docs = [
            _player_doc(player_id=i, name=f"Player {i}", streaks=_streak(games=i, points=i))
            for i in range(3, 10)  # streak lengths 3..9, 7 qualifying players
        ]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=docs,
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        games = [e["games"] for e in doc["active_point_streaks"]]
        assert games == [9, 8, 7, 6, 5]  # top 5, longest first

    def test_goalies_excluded_not_applicable_status(self) -> None:
        docs = [
            _player_doc(
                player_id=1,
                name="Goalie",
                role="goalie",
                position="G",
                position_group="goalie",
                streaks=_NOT_APPLICABLE_STREAKS,
            ),
            _player_doc(player_id=2, name="Skater", streaks=_streak(games=5, points=5)),
        ]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=docs,
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        names = [e["name"] for e in doc["active_point_streaks"]]
        assert names == ["Skater"]

    def test_entry_carries_goals_assists_points_and_start_date(self) -> None:
        docs = [
            _player_doc(
                player_id=1,
                name="Hot Streak",
                position="LW",
                streaks=_streak(games=4, goals=3, assists=3, points=6, start_date="2026-11-05"),
            )
        ]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=docs,
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        entry = doc["active_point_streaks"][0]
        assert entry == {
            "player_id": 1,
            "name": "Hot Streak",
            "position": "LW",
            "games": 4,
            "goals": 3,
            "assists": 3,
            "points": 6,
            "start_date": "2026-11-05",
        }

    def test_empty_when_no_one_qualifies(self) -> None:
        docs = [_player_doc(player_id=1, streaks=_streak(games=1, points=1))]
        doc = build_team_summary_document(
            league="nhl",
            team="DET",
            season="20262027",
            player_docs=docs,
            skater_peer_doc={"players": []},
            goalie_peer_doc={"players": []},
            min_games_played_for_leaders=10,
            show_streak_min_games=3,
            generated_at="now",
            data_source="fixtures",
        )
        assert doc["active_point_streaks"] == []
