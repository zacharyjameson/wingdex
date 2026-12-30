from __future__ import annotations

import json
from pathlib import Path

import pytest

from wingdex_pipeline.ingest import ingest_team_games, ingest_team_shots
from wingdex_pipeline.io_paths import career_doc_path, player_doc_path
from wingdex_pipeline.league_config import stat_definitions
from wingdex_pipeline.metrics.player_metrics import (
    ROLLING_WINDOW_GAMES,
    build_player_document,
    build_pool,
    collect_player_game_rows,
    compute_and_write_player_metrics,
)
from wingdex_pipeline.peers import refresh_league_peers
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.sources.nhl import NHLFixtureSource

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "nhl"

SKATER_STAT_DEFS = [
    sd for sd in stat_definitions("nhl") if sd["applies_to"] in ("forward_defense", "forward", "defense")
]
GOALIE_STAT_DEFS = [sd for sd in stat_definitions("nhl") if sd["applies_to"] == "goalie"]


def _game(player_id: int, game_id: int, game_date: str, **overrides) -> dict:
    row = {
        "player_id": player_id,
        "name": "Test Player",
        "sweater_number": 99,
        "position": "C",
        "position_group": "forward",
        "goals": 0,
        "assists": 0,
        "points": 0,
        "plus_minus": 0,
        "pim": 0,
        "shots_on_goal": 0,
        "hits": 0,
        "blocked_shots": 0,
        "giveaways": 0,
        "takeaways": 0,
        "faceoff_win_pct": 0.5,
        "toi_seconds": 1200,
        "shifts": 15,
        # Real per-game rows get this from collect_player_game_rows (see
        # test_collect_player_game_rows_adds_game_count below) -- added
        # here too so a hand-built own_games list in these
        # build_player_document unit tests behaves the same way the per-game
        # stats (points_per_game etc., 2026-12-17) do in production.
        "game_count": 1,
    }
    row.update(overrides)
    row["game_id"] = game_id
    row["game_date"] = game_date
    return row


def _skater_peer_row(**overrides) -> dict:
    row = {
        "player_id": 1,
        "name": "Test Player",
        "team": "DET",
        "position": "C",
        "position_group": "forward",
        "games_played": 20,
        "toi_seconds": 9000,
        "goals": 5,
        "assists": 5,
        "points": 10,
        "shots": 50,
        "hits": 20,
        "blocked_shots": 10,
        "giveaways": 15,
        "takeaways": 10,
        "faceoff_win_pct": 0.5,
        "points_per_60": 2.0,
        "shots_per_60": 10.0,
        "hits_per_60": 4.0,
        "blocked_shots_per_60": 2.0,
        "takeaway_giveaway_diff": -5,
        # Derived fields _with_derived_peer_fields would normally compute
        # from points/shots/hits/blocked_shots/games_played (2026-12-17
        # per-game stats) -- included directly here since these unit
        # tests build peer rows by hand, bypassing that augmentation step.
        "points_per_game": 0.5,
        "shots_per_game": 2.5,
        "hits_per_game": 1.0,
        "blocked_shots_per_game": 0.5,
    }
    row.update(overrides)
    return row


class TestCollectPlayerGameRows:
    def test_groups_rows_by_player_in_chronological_order(self) -> None:
        docs = [
            {
                "game_id": 1,
                "game_date": "2026-12-01",
                "opponent": "TOR",
                "home_away": "home",
                "skaters": [_game(10, 1, "2026-12-01", points=1)],
                "goalies": [],
            },
            {
                "game_id": 2,
                "game_date": "2026-12-03",
                "opponent": "CHI",
                "home_away": "away",
                "skaters": [_game(10, 2, "2026-12-03", points=2)],
                "goalies": [_game(99, 2, "2026-12-03")],
            },
        ]
        skater_rows, goalie_rows = collect_player_game_rows(docs)
        assert [r["points"] for r in skater_rows[10]] == [1, 2]
        assert [r["game_date"] for r in skater_rows[10]] == ["2026-12-01", "2026-12-03"]
        assert [r["opponent"] for r in skater_rows[10]] == ["TOR", "CHI"]
        assert [r["home_away"] for r in skater_rows[10]] == ["home", "away"]
        assert 99 in goalie_rows

    def test_player_with_zero_appearances_is_simply_absent(self) -> None:
        # "A player with no games in the last 10": if a player never
        # appears in any ingested game doc, they're not a key in the
        # dict at all -- compute_and_write_player_metrics only iterates
        # over dict keys, so such a player never gets a document and
        # the rolling-window code is never even asked to handle an
        # empty list for them in practice (it's tested directly for
        # robustness in test_rates.py / test_player_metrics.py anyway).
        docs = [
            {
                "game_id": 1,
                "game_date": "2026-12-01",
                "opponent": "TOR",
                "home_away": "home",
                "skaters": [],
                "goalies": [],
            }
        ]
        skater_rows, _ = collect_player_game_rows(docs)
        assert 404 not in skater_rows


class TestBuildPool:
    def test_filters_by_position_group_and_threshold(self) -> None:
        peers = [
            _skater_peer_row(player_id=1, position_group="forward", toi_seconds=9000, points_per_60=1.0),
            # below threshold:
            _skater_peer_row(player_id=2, position_group="forward", toi_seconds=5000, points_per_60=9.0),
            # wrong position group:
            _skater_peer_row(player_id=3, position_group="defense", toi_seconds=9000, points_per_60=5.0),
        ]
        pool = build_pool(
            peers,
            stat_field="points_per_60",
            min_sample_field="toi_seconds",
            min_sample_value=9000,
            position_group="forward",
        )
        assert pool == [1.0]

    def test_excludes_players_with_none_value(self) -> None:
        peers = [
            _skater_peer_row(
                player_id=1, position_group="forward", toi_seconds=9000, hits_blocks_per_60=None
            ),
            _skater_peer_row(player_id=2, position_group="forward", toi_seconds=9000, hits_blocks_per_60=4.0),
        ]
        pool = build_pool(
            peers,
            stat_field="hits_blocks_per_60",
            min_sample_field="toi_seconds",
            min_sample_value=9000,
            position_group="forward",
        )
        assert pool == [4.0]


class TestBuildPlayerDocumentSkater:
    def test_player_exactly_at_threshold_meets_min_sample(self) -> None:
        peer_row = _skater_peer_row(toi_seconds=9000)  # exactly the NHL threshold
        own_games = [_game(1, 1, "2026-12-01", toi_seconds=1200)]
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=peer_row,
            own_games=own_games,
            stat_defs=SKATER_STAT_DEFS,
            pools={},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        assert doc["meets_min_sample"] is True
        assert doc["min_sample"] == {"metric": "skater_toi_seconds", "threshold": 9000, "actual": 9000}

    def test_data_source_is_written_verbatim_not_inferred(self) -> None:
        # data_source is a plain pass-through of the caller's own value --
        # never guessed from any other field on the document. Check both
        # values round-trip, not just the one every other test in this
        # file happens to pass.
        for source in ("live", "fixtures"):
            doc = build_player_document(
                league="nhl",
                season="20262027",
                role="skater",
                player_id=1,
                peer_row=_skater_peer_row(toi_seconds=9000),
                own_games=[_game(1, 1, "2026-12-01", toi_seconds=1200)],
                stat_defs=SKATER_STAT_DEFS,
                pools={},
                min_sample_value=9000,
                min_sample_field="toi_seconds",
                generated_at="now",
                data_source=source,
            )
            assert doc["data_source"] == source

    def test_player_one_second_below_threshold_does_not_meet_min_sample(self) -> None:
        # 8999s is one second below the established min_sample bar
        # (9000) but well above the early_read floor (300s) -- so this
        # is now a "settling" confidence tier, not a flat "limited
        # sample." With NO shrinkage context passed (same as every
        # other pre-existing build_player_document call in this test
        # file that doesn't care about early-read), there's no prior/
        # early pool to shrink against, so the percentile still can't
        # be computed -- status falls to "no_data", not "ranked", and
        # meets_min_sample (== established tier) is still False. See
        # TestEarlyReadShrinkage below for the full shrinkage-enabled
        # path.
        peer_row = _skater_peer_row(toi_seconds=8999)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=peer_row,
            own_games=[_game(1, 1, "2026-12-01")],
            stat_defs=SKATER_STAT_DEFS,
            pools={},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        assert doc["meets_min_sample"] is False
        assert doc["confidence"]["season"]["tier"] == "settling"
        rankable_stats = [s for s in doc["stats"] if s["key"] != "giveaway_takeaway_diff"]
        assert all(s["status"] == "no_data" for s in rankable_stats)
        assert all(s["confidence_tier"] == "settling" for s in rankable_stats)
        assert all(s["percentile"] is None for s in rankable_stats)

    def test_giveaway_takeaway_diff_always_unranked_even_above_threshold(self) -> None:
        peer_row = _skater_peer_row(toi_seconds=20000)  # well above threshold
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=peer_row,
            own_games=[_game(1, 1, "2026-12-01")],
            stat_defs=SKATER_STAT_DEFS,
            pools={"giveaway_takeaway_diff": [1, 2, 3]},  # even with a pool, must stay unranked
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        gt = next(s for s in doc["stats"] if s["key"] == "giveaway_takeaway_diff")
        assert gt["status"] == "unranked"
        assert gt["percentile"] is None
        assert gt["comparability"] == "scorer_dependent"
        assert gt["trend"]["direction"] is None  # no up/down framing, ever
        assert gt["trend"]["status"] == "not_applicable"

    def test_missing_season_value_gives_no_data_status(self) -> None:
        # Simulates a player who met the TOI threshold but is missing
        # from the realtime report (hits/blocks/giveaways/takeaways all
        # None) -- can't rank a stat we don't have a number for.
        peer_row = _skater_peer_row(toi_seconds=20000, hits_per_60=None)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=peer_row,
            own_games=[_game(1, 1, "2026-12-01")],
            stat_defs=SKATER_STAT_DEFS,
            pools={"hits_per_60": [1.0, 2.0, 3.0, 4.0, 5.0]},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        hb = next(s for s in doc["stats"] if s["key"] == "hits_per_60")
        assert hb["status"] == "no_data"
        assert hb["percentile"] is None

    def test_percentile_computed_against_given_pool(self) -> None:
        peer_row = _skater_peer_row(toi_seconds=20000, points_per_60=4.0)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=peer_row,
            own_games=[_game(1, 1, "2026-12-01")],
            stat_defs=SKATER_STAT_DEFS,
            pools={"points_per_60": [1.0, 2.0, 3.0, 4.0, 5.0]},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        pts = next(s for s in doc["stats"] if s["key"] == "points_per_60")
        assert pts["status"] == "ranked"
        # 4.0 in [1,2,3,4,5]: 3 less, 1 equal -> 100*(3+0.5)/5 = 70.0
        assert pts["percentile"] == 70.0

    def test_multi_team_flag_set_from_comma_in_team_string(self) -> None:
        traded_in = _skater_peer_row(team="MTL,DET")
        not_traded = _skater_peer_row(team="DET")
        for peer_row, expected in [(traded_in, True), (not_traded, False)]:
            doc = build_player_document(
                league="nhl",
                season="20262027",
                role="skater",
                player_id=1,
                peer_row=peer_row,
                own_games=[_game(1, 1, "2026-12-01")],
                stat_defs=SKATER_STAT_DEFS,
                pools={},
                min_sample_value=9000,
                min_sample_field="toi_seconds",
                generated_at="now",
                data_source="fixtures",
            )
            assert doc["multi_team_season"] is expected

    def test_rolling_window_caps_at_ten_most_recent_games(self) -> None:
        # 15 games, each with a different point total -- only the LAST
        # 10 (by chronological order already enforced by the orchestration
        # layer) should feed the rolling calculation.
        games = [_game(1, i, f"2026-10-{i:02d}", points=1, toi_seconds=600) for i in range(1, 16)]
        peer_row = _skater_peer_row(toi_seconds=20000)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=peer_row,
            own_games=games,
            stat_defs=SKATER_STAT_DEFS,
            pools={},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        pts = next(s for s in doc["stats"] if s["key"] == "points_per_60")
        assert pts["trend"]["rolling_games_count"] == ROLLING_WINDOW_GAMES == 10
        # season_with_team_value uses ALL 15 games, not just the window.
        assert doc["games_played_with_team"] == 15
        # Every game is identical (1 point, 600s), so rolling == season
        # exactly -- a full window, evaluated, and correctly "no clear change."
        assert pts["trend"]["status"] == "ok"
        assert pts["trend"]["direction"] == "no_clear_change"

    def test_full_season_history_gives_full_window_and_clears_min_sample_gate(self) -> None:
        # Regression for the 2026-12-18 recurrence of the "Raymond
        # last-10 window" investigation: a realistic ~1/3-of-a-season
        # history (33 games, matching the real DET game count at the
        # time of that investigation) must produce a FULL 10-game
        # rolling window and must clear the min-sample gate -- it must
        # NOT reproduce the "1 game, not enough games yet" shape that
        # the committed single-game fixtures (deliberately) produce.
        # That symptom turned out to be a stray WINGDEX_DATA_DIR=
        # ./sample-data left set in a long-running dev server's
        # environment, not a pipeline bug -- this test pins down that
        # the real computation, given a real-shaped history, has never
        # had the bug the symptom looked like.
        # 31 October games + 2 November games = 33, all valid calendar
        # dates (unlike a naive "2026-10-32" would be) -- the last 10
        # (games 24-33) span Oct 24 through Nov 2.
        oct_games = [_game(1, i, f"2026-10-{i:02d}", points=1, toi_seconds=1200) for i in range(1, 32)]
        nov_games = [_game(1, 31 + i, f"2026-11-{i:02d}", points=1, toi_seconds=1200) for i in range(1, 3)]
        games = oct_games + nov_games
        peer_row = _skater_peer_row(toi_seconds=39600)  # 33 * 1200
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=peer_row,
            own_games=games,
            stat_defs=SKATER_STAT_DEFS,
            pools={},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        assert doc["games_played_with_team"] == 33
        assert doc["meets_min_sample"] is True
        window = doc["last10_window"]
        assert window["games_count"] == ROLLING_WINDOW_GAMES == 10
        assert window["is_full_window"] is True
        assert window["start_date"] == "2026-10-24"
        assert window["end_date"] == "2026-11-02"

        pts = next(s for s in doc["stats"] if s["key"] == "points_per_60")
        assert pts["trend"]["rolling_games_count"] == 10
        assert pts["trend"]["status"] != "insufficient_games"

    def test_zero_games_produces_null_trend_without_crashing(self) -> None:
        # Direct robustness check: build_player_document must not crash
        # if ever called with an empty game list (defense in depth, even
        # though the orchestration layer never does this in practice --
        # see TestCollectPlayerGameRows above).
        peer_row = _skater_peer_row(toi_seconds=20000)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=peer_row,
            own_games=[],
            stat_defs=SKATER_STAT_DEFS,
            pools={},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        assert doc["games_played_with_team"] == 0
        for stat in doc["stats"]:
            assert stat["trend"]["rolling_value"] is None
            assert stat["trend"]["rolling_games_count"] == 0
            assert stat["trend"]["direction"] is None
            # puck_management (giveaway_takeaway_diff) never gets a
            # trend at all; every other category is gated on game count.
            assert stat["trend"]["status"] in ("insufficient_games", "not_applicable")

    def test_fewer_than_rolling_window_games_gets_not_enough_games_status(self) -> None:
        # The real-world case this change was about: a player with, say,
        # 3 games with this team must get an honest "not enough games
        # yet" trend status, never a (misleadingly precise-looking)
        # "no clear change" computed from a 3-game window.
        games = [_game(1, i, f"2026-12-0{i}", points=5, toi_seconds=1200) for i in range(1, 4)]
        peer_row = _skater_peer_row(toi_seconds=20000)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=peer_row,
            own_games=games,
            stat_defs=SKATER_STAT_DEFS,
            pools={},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        pts = next(s for s in doc["stats"] if s["key"] == "points_per_60")
        assert pts["trend"]["rolling_games_count"] == 3
        assert pts["trend"]["status"] == "insufficient_games"
        assert pts["trend"]["direction"] is None
        assert pts["trend"]["direction_label"] == "not enough games yet"

    def test_low_event_count_gets_insufficient_power_status_not_no_clear_change(self) -> None:
        # A full 10-game rolling window, but a depth player who recorded
        # only a couple of points across it -- the exact "too few events
        # to call a trend" case from the owner's Phase 2b review. Must
        # NOT be reported as "no clear change", which would imply we
        # checked and found no real change, when the honest answer is we
        # don't have enough signal to say anything.
        games = [
            _game(1, i, f"2026-10-{i:02d}", points=(1 if i in (1, 2) else 0), toi_seconds=600)
            for i in range(1, 11)
        ]
        peer_row = _skater_peer_row(toi_seconds=20000)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=peer_row,
            own_games=games,
            stat_defs=SKATER_STAT_DEFS,
            pools={},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        pts = next(s for s in doc["stats"] if s["key"] == "points_per_60")
        assert pts["trend"]["rolling_games_count"] == 10
        assert pts["trend"]["status"] == "insufficient_power"
        assert pts["trend"]["direction"] is None
        assert pts["trend"]["direction_label"] == "too few events to call a trend"

    def test_real_hot_stretch_with_full_window_is_flagged_up(self) -> None:
        # 20 quiet games, then a genuinely hot 10-game stretch with a
        # much higher scoring rate at the same ice time -- large enough
        # and sustained enough that it should clear the noise threshold
        # and get flagged "trending up", not dismissed as noise.
        quiet = [_game(1, i, f"2026-10-{i:02d}", points=0, toi_seconds=900) for i in range(1, 21)]
        hot = [_game(1, 20 + i, f"2026-11-{i:02d}", points=3, toi_seconds=900) for i in range(1, 11)]
        peer_row = _skater_peer_row(toi_seconds=20000)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=peer_row,
            own_games=quiet + hot,
            stat_defs=SKATER_STAT_DEFS,
            pools={},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        pts = next(s for s in doc["stats"] if s["key"] == "points_per_60")
        assert pts["trend"]["status"] == "ok"
        assert pts["trend"]["direction"] == "up"
        assert pts["trend"]["direction_label"] == "trending up"

    def test_season_and_last10_form_can_disagree_in_the_full_document(self) -> None:
        # Full build_player_document wiring check (not just the pure
        # form.py functions, already covered in test_form.py): a player
        # on a career-best season (season hot, vs. his own career
        # baseline) who has cooled off recently (last10 cold, vs. his
        # own season-with-team rate) -- both tags should fire
        # independently in the real document.
        hot_start = [_game(1, i, f"2026-10-{i:02d}", points=3, toi_seconds=900) for i in range(1, 21)]
        # The cooling-off stretch's LATEST game is pointless, not one,
        # (Phase A, point streaks): a last-10 window where every single
        # game still nets a point is, BY DEFINITION, an active point
        # streak -- which would also qualify the last10 "on fire" tag via
        # the new streak path (see metrics/streaks.py/form.py) and make
        # this fixture self-contradictory ("ice cold" while extending a
        # 30-game point streak). Breaking only the very last game keeps
        # this a genuine cold-vs-season-hot stretch (current point streak
        # resets to 0, so the streak test doesn't qualify) while keeping
        # 9 of the 10 rolling games' points as real Poisson events, well
        # above POISSON_MIN_EVENTS_FOR_TREND_POWER -- an all-zero window
        # has too few events for the rate-based trend test to have any
        # power at all, which isn't what this test is checking.
        cool_recently = [
            _game(1, 20 + i, f"2026-11-{i:02d}", points=1, toi_seconds=900) for i in range(1, 10)
        ] + [_game(1, 30, "2026-11-10", points=0, toi_seconds=900)]
        peer_row = _skater_peer_row(toi_seconds=20000, points_per_60=11.0)
        career_doc = {
            "status": "ok",
            "prior_seasons_included": [20252026],
            "prior_games": 100,
            "baselines": {
                "points_per_60": {"value": 2.0, "numerator_sum": 100.0, "denominator_sum": 180000.0},
            },
        }
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=peer_row,
            own_games=hot_start + cool_recently,
            stat_defs=SKATER_STAT_DEFS,
            pools={"points_per_60": [3.0, 5.0, 7.0, 9.0, 11.0]},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
            career_doc=career_doc,
        )
        pts = next(s for s in doc["stats"] if s["key"] == "points_per_60")
        assert pts["career"]["status"] == "ok"
        assert pts["career"]["direction"] == "up"
        assert pts["trend"]["status"] == "ok"
        assert pts["trend"]["direction"] == "down"
        assert pts["form"]["season"]["tag"] == "on_fire"
        assert pts["form"]["last10"]["tag"] == "ice_cold"


class TestBuildPlayerDocumentGoalie:
    def _goalie_peer_row(self, **overrides) -> dict:
        row = {
            "player_id": 50,
            "name": "Test Goalie",
            "team": "DET",
            "games_played": 10,
            "wins": 5,
            "losses": 4,
            "ot_losses": 1,
            "shots_against": 300,
            "saves": 270,
            "goals_against": 30,
            "save_pct": 0.9,
            "gaa": 2.5,
            "shutouts": 1,
            "toi_seconds": 36000,
        }
        row.update(overrides)
        return row

    def _goalie_game(self, player_id: int, game_id: int, game_date: str, **overrides) -> dict:
        row = {
            "player_id": player_id,
            "name": "Test Goalie",
            "sweater_number": 1,
            "position": "G",
            "shots_against": 25,
            "saves": 23,
            "goals_against": 2,
            "save_pct": 0.92,
            "toi_seconds": 3600,
            "decision": "W",
            "starter": True,
        }
        row.update(overrides)
        row["game_id"] = game_id
        row["game_date"] = game_date
        return row

    def test_below_threshold_goalie_gets_limited_sample(self) -> None:
        # 39 shots against is below the established min_sample bar
        # (250) but above the early_read floor (5 shots) -- an
        # "early_read" tier, not insufficient. With no shrinkage
        # context passed, there's nothing to shrink against, so the
        # percentile still can't be computed (status "no_data", not
        # "limited_sample" -- that status is now reserved for below
        # the much smaller early-read floor). See
        # TestEarlyReadShrinkage below for the full shrinkage path and
        # TestBuildPlayerDocumentGoalie::test_goalie_below_early_read_floor_gets_limited_sample
        # for the genuinely-insufficient case.
        peer_row = self._goalie_peer_row(shots_against=39)  # real Postava-like case
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="goalie",
            player_id=50,
            peer_row=peer_row,
            own_games=[self._goalie_game(50, 1, "2026-12-01")],
            stat_defs=GOALIE_STAT_DEFS,
            pools={},
            min_sample_value=250,
            min_sample_field="shots_against",
            generated_at="now",
            data_source="fixtures",
        )
        assert doc["meets_min_sample"] is False
        assert doc["confidence"]["season"]["tier"] == "early_read"
        save_pct = next(s for s in doc["stats"] if s["key"] == "save_pct")
        assert save_pct["status"] == "no_data"
        assert save_pct["confidence_tier"] == "early_read"
        assert save_pct["percentile"] is None

    def test_goalie_below_early_read_floor_gets_limited_sample(self) -> None:
        # 2 shots against is below EVEN the early-read floor (5 shots)
        # -- genuinely insufficient, no percentile of any kind.
        peer_row = self._goalie_peer_row(shots_against=2)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="goalie",
            player_id=50,
            peer_row=peer_row,
            own_games=[self._goalie_game(50, 1, "2026-12-01")],
            stat_defs=GOALIE_STAT_DEFS,
            pools={},
            min_sample_value=250,
            min_sample_field="shots_against",
            generated_at="now",
            data_source="fixtures",
        )
        assert doc["meets_min_sample"] is False
        assert doc["confidence"]["season"]["tier"] == "insufficient"
        save_pct = next(s for s in doc["stats"] if s["key"] == "save_pct")
        assert save_pct["status"] == "limited_sample"
        assert save_pct["percentile"] is None

    def test_above_threshold_goalie_gets_ranked_with_save_pct_headline(self) -> None:
        peer_row = self._goalie_peer_row(shots_against=500, save_pct=0.91)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="goalie",
            player_id=50,
            peer_row=peer_row,
            own_games=[self._goalie_game(50, 1, "2026-12-01")],
            stat_defs=GOALIE_STAT_DEFS,
            pools={"save_pct": [0.88, 0.89, 0.9, 0.91, 0.92]},
            min_sample_value=250,
            min_sample_field="shots_against",
            generated_at="now",
            data_source="fixtures",
        )
        save_pct = next(s for s in doc["stats"] if s["key"] == "save_pct")
        gaa = next(s for s in doc["stats"] if s["key"] == "gaa")
        assert save_pct["headline"] is True
        assert gaa["headline"] is False
        assert save_pct["status"] == "ranked"

    def test_gaa_is_lower_is_better_lowest_value_gets_highest_percentile(self) -> None:
        # GAA: fewer goals against is better, so the LOWEST value in the
        # pool must get the HIGHEST percentile -- the opposite of a
        # higher-is-better stat like points_per_60. This is the exact
        # bug from the owner's Phase 2b review (Gibson's 3.40 GAA showing
        # at the 81.9th percentile despite being worse than league
        # average).
        best_goalie = self._goalie_peer_row(gaa=2.0)  # lowest GAA = best
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="goalie",
            player_id=50,
            peer_row=best_goalie,
            own_games=[self._goalie_game(50, 1, "2026-12-01")],
            stat_defs=GOALIE_STAT_DEFS,
            pools={"gaa": [2.0, 2.5, 3.0, 3.5, 4.0]},
            min_sample_value=250,
            min_sample_field="shots_against",
            generated_at="now",
            data_source="fixtures",
        )
        gaa = next(s for s in doc["stats"] if s["key"] == "gaa")
        assert gaa["higher_is_better"] is False
        # Raw percentile_rank(2.0, pool) would be 10.0 (lowest in pool);
        # flipped: 100 - 10.0 = 90.0.
        assert gaa["percentile"] == 90.0

    def test_gaa_highest_value_gets_lowest_percentile(self) -> None:
        worst_goalie = self._goalie_peer_row(gaa=4.0)  # highest GAA = worst
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="goalie",
            player_id=50,
            peer_row=worst_goalie,
            own_games=[self._goalie_game(50, 1, "2026-12-01")],
            stat_defs=GOALIE_STAT_DEFS,
            pools={"gaa": [2.0, 2.5, 3.0, 3.5, 4.0]},
            min_sample_value=250,
            min_sample_field="shots_against",
            generated_at="now",
            data_source="fixtures",
        )
        gaa = next(s for s in doc["stats"] if s["key"] == "gaa")
        # Raw percentile_rank(4.0, pool) would be 90.0 (highest in pool);
        # flipped: 100 - 90.0 = 10.0.
        assert gaa["percentile"] == 10.0

    def test_save_pct_is_higher_is_better_unaffected_by_flip(self) -> None:
        # Sanity check that the fix is specific to lower-is-better stats
        # -- save_pct (higher is better) must be completely unaffected.
        best_goalie = self._goalie_peer_row(shots_against=500, save_pct=0.92)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="goalie",
            player_id=50,
            peer_row=best_goalie,
            own_games=[self._goalie_game(50, 1, "2026-12-01")],
            stat_defs=GOALIE_STAT_DEFS,
            pools={"save_pct": [0.88, 0.89, 0.9, 0.91, 0.92]},
            min_sample_value=250,
            min_sample_field="shots_against",
            generated_at="now",
            data_source="fixtures",
        )
        save_pct = next(s for s in doc["stats"] if s["key"] == "save_pct")
        assert save_pct["higher_is_better"] is True
        assert save_pct["percentile"] == 90.0

    def test_points_per_60_higher_is_better_flag_present(self) -> None:
        peer_row = _skater_peer_row(toi_seconds=20000, points_per_60=4.0)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=peer_row,
            own_games=[_game(1, 1, "2026-12-01")],
            stat_defs=SKATER_STAT_DEFS,
            pools={"points_per_60": [1.0, 2.0, 3.0, 4.0, 5.0]},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        pts = next(s for s in doc["stats"] if s["key"] == "points_per_60")
        assert pts["higher_is_better"] is True
        assert pts["percentile"] == 70.0

    def test_headline_form_mirrors_points_per_60_not_other_skater_stats(self) -> None:
        # points_per_60 is the only skater stat flagged headline:true in
        # config/leagues.json -- headline_form must be a copy of
        # exactly that stat's own form, not shots/hits/blocks.
        peer_row = _skater_peer_row(toi_seconds=20000, points_per_60=4.0)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=peer_row,
            own_games=[_game(1, 1, "2026-12-01")],
            stat_defs=SKATER_STAT_DEFS,
            pools={"points_per_60": [1.0, 2.0, 3.0, 4.0, 5.0]},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        pts = next(s for s in doc["stats"] if s["key"] == "points_per_60")
        assert pts["headline"] is True
        assert doc["headline_form"]["stat_key"] == "points_per_60"
        assert doc["headline_form"]["stat_label"] == "Scoring form"
        assert doc["headline_form"]["last10"] == pts["form"]["last10"]
        assert doc["headline_form"]["season"] == pts["form"]["season"]

    def test_save_pct_rolling_is_ratio_of_sums_not_average(self) -> None:
        # Two starts with very different shot volumes -- ratio-of-sums
        # over saves/shots-against, not an average of each game's %.
        games = [
            self._goalie_game(50, 1, "2026-12-01", saves=9, shots_against=10),  # .900 on low volume
            self._goalie_game(50, 2, "2026-12-03", saves=28, shots_against=30),  # .933 on high volume
        ]
        peer_row = self._goalie_peer_row(shots_against=500)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="goalie",
            player_id=50,
            peer_row=peer_row,
            own_games=games,
            stat_defs=GOALIE_STAT_DEFS,
            pools={},
            min_sample_value=250,
            min_sample_field="shots_against",
            generated_at="now",
            data_source="fixtures",
        )
        save_pct = next(s for s in doc["stats"] if s["key"] == "save_pct")
        # ratio of sums: (9+28)/(10+30) = 37/40 = 0.925
        assert save_pct["trend"]["rolling_value"] == 0.925
        naive_average_of_two_percentages = (0.9 + 0.9333333) / 2
        assert save_pct["trend"]["rolling_value"] != round(naive_average_of_two_percentages, 3)

    def test_headline_form_mirrors_save_pct_not_gaa(self) -> None:
        # save_pct is the only goalie stat flagged headline:true in
        # config/leagues.json -- headline_form must be a copy of
        # exactly that stat's own form, not gaa's.
        peer_row = self._goalie_peer_row(shots_against=500)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="goalie",
            player_id=50,
            peer_row=peer_row,
            own_games=[self._goalie_game(50, 1, "2026-12-01")],
            stat_defs=GOALIE_STAT_DEFS,
            pools={},
            min_sample_value=250,
            min_sample_field="shots_against",
            generated_at="now",
            data_source="fixtures",
        )
        save_pct = next(s for s in doc["stats"] if s["key"] == "save_pct")
        assert save_pct["headline"] is True
        assert doc["headline_form"]["stat_key"] == "save_pct"
        assert doc["headline_form"]["stat_label"] == "Save percentage form"
        assert doc["headline_form"]["last10"] == save_pct["form"]["last10"]
        assert doc["headline_form"]["season"] == save_pct["form"]["season"]


class TestLast10TotalsAndGames:
    """`last10_totals`/`season_totals_with_team`/`last10_games`: plain
    box-score sums over the SAME rolling/season-with-team windows the
    rest of this document already uses, verified against hand-computed
    known examples (never asserted by re-deriving the same arithmetic
    the production code uses -- that would just test itself)."""

    def test_skater_known_example_sums_across_three_games(self) -> None:
        # Three known games, hand-summed below -- goals 1+0+2=3,
        # assists 0+1+1=2, points 1+1+3=5 (points isn't goals+assists in
        # the raw data, but matches here by construction), shots
        # 2+3+4=9, hits 1+2+0=3, blocked_shots 0+1+1=2, plus_minus
        # 1+(-1)+2=2, pim 0+2+0=2, toi_seconds 1000+1100+900=3000 over 3
        # games -> avg 1000.0.
        own_games = [
            _game(
                1,
                1,
                "2026-11-01",
                goals=1,
                assists=0,
                points=1,
                shots_on_goal=2,
                hits=1,
                blocked_shots=0,
                plus_minus=1,
                pim=0,
                toi_seconds=1000,
                opponent="TOR",
                home_away="home",
            ),
            _game(
                1,
                2,
                "2026-11-03",
                goals=0,
                assists=1,
                points=1,
                shots_on_goal=3,
                hits=2,
                blocked_shots=1,
                plus_minus=-1,
                pim=2,
                toi_seconds=1100,
                opponent="CHI",
                home_away="away",
            ),
            _game(
                1,
                3,
                "2026-11-05",
                goals=2,
                assists=1,
                points=3,
                shots_on_goal=4,
                hits=0,
                blocked_shots=1,
                plus_minus=2,
                pim=0,
                toi_seconds=900,
                opponent="BOS",
                home_away="home",
            ),
        ]
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=_skater_peer_row(toi_seconds=20000),
            own_games=own_games,
            stat_defs=SKATER_STAT_DEFS,
            pools={},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        expected_totals = {
            "games": 3,
            "goals": 3,
            "assists": 2,
            "points": 5,
            "shots": 9,
            "hits": 3,
            "blocked_shots": 2,
            "plus_minus": 2,
            "pim": 2,
            "avg_toi_seconds": 1000.0,
            "shots_against": None,
            "saves": None,
            "goals_against": None,
            "save_pct": None,
        }
        # Only 3 games ever played with this team: BOTH the rolling
        # last-10 window and the season-with-team window are this same
        # 3-game total (fewer than the full 10-game window -- the
        # honest "N games" case, not silently implied as a full look).
        assert doc["last10_totals"] == expected_totals
        assert doc["season_totals_with_team"] == expected_totals
        assert doc["last10_window"]["games_count"] == 3
        assert doc["last10_window"]["is_full_window"] is False

        games = doc["last10_games"]
        assert len(games) == 3
        assert [g["game_id"] for g in games] == [1, 2, 3]
        # Chronological order (oldest first), matching last10_window's
        # own start_date/end_date convention.
        assert [g["game_date"] for g in games] == ["2026-11-01", "2026-11-03", "2026-11-05"]
        assert games[0] == {
            "game_id": 1,
            "game_date": "2026-11-01",
            "opponent": "TOR",
            "home_away": "home",
            "goals": 1,
            "assists": 0,
            "points": 1,
            "shots": 2,
            "hits": 1,
            "blocked_shots": 0,
            "plus_minus": 1,
            "pim": 0,
            "toi_seconds": 1000,
            "toi_unavailable_reason": None,
            "shots_against": None,
            "saves": None,
            "goals_against": None,
            "save_pct": None,
        }

    def test_rolling_window_is_only_the_last_10_of_a_longer_season(self) -> None:
        # 12 games played with this team: season_totals_with_team must
        # cover all 12, but last10_totals/last10_games must cover only
        # the most recent 10 (games 3..12, dropping games 1-2) -- the
        # same own_games[-ROLLING_WINDOW_GAMES:] slice every other stat
        # in this document already uses.
        own_games = [
            _game(1, i, f"2026-11-{i:02d}", goals=1, toi_seconds=1000, opponent="TOR", home_away="home")
            for i in range(1, 13)
        ]
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="skater",
            player_id=1,
            peer_row=_skater_peer_row(toi_seconds=20000),
            own_games=own_games,
            stat_defs=SKATER_STAT_DEFS,
            pools={},
            min_sample_value=9000,
            min_sample_field="toi_seconds",
            generated_at="now",
            data_source="fixtures",
        )
        assert doc["season_totals_with_team"]["games"] == 12
        assert doc["season_totals_with_team"]["goals"] == 12
        assert doc["last10_totals"]["games"] == 10
        assert doc["last10_totals"]["goals"] == 10
        assert doc["last10_window"]["is_full_window"] is True
        assert [g["game_id"] for g in doc["last10_games"]] == list(range(3, 13))

    def test_goalie_known_example_totals_and_games(self) -> None:
        # Two known starts: shots_against 25+30=55, saves 23+28=51,
        # goals_against 2+2=4, save_pct = 51/55 = 0.927 (ratio of SUMS,
        # not the average of the two games' own save_pct), toi_seconds
        # 3600+3500=7100 over 2 games -> avg 3550.0.
        own_games = [
            TestBuildPlayerDocumentGoalie()._goalie_game(
                50,
                1,
                "2026-12-01",
                shots_against=25,
                saves=23,
                goals_against=2,
                save_pct=0.92,
                toi_seconds=3600,
                opponent="TOR",
                home_away="home",
            ),
            TestBuildPlayerDocumentGoalie()._goalie_game(
                50,
                2,
                "2026-12-03",
                shots_against=30,
                saves=28,
                goals_against=2,
                save_pct=0.9333,
                toi_seconds=3500,
                opponent="CHI",
                home_away="away",
            ),
        ]

        peer_row = TestBuildPlayerDocumentGoalie()._goalie_peer_row(shots_against=500)
        doc = build_player_document(
            league="nhl",
            season="20262027",
            role="goalie",
            player_id=50,
            peer_row=peer_row,
            own_games=own_games,
            stat_defs=GOALIE_STAT_DEFS,
            pools={},
            min_sample_value=250,
            min_sample_field="shots_against",
            generated_at="now",
            data_source="fixtures",
        )
        expected_totals = {
            "games": 2,
            "goals": None,
            "assists": None,
            "points": None,
            "shots": None,
            "hits": None,
            "blocked_shots": None,
            "plus_minus": None,
            "pim": None,
            "avg_toi_seconds": 3550.0,
            "shots_against": 55,
            "saves": 51,
            "goals_against": 4,
            "save_pct": 0.927,
        }
        assert doc["last10_totals"] == expected_totals
        assert doc["season_totals_with_team"] == expected_totals

        games = doc["last10_games"]
        assert len(games) == 2
        assert games[0]["shots_against"] == 25
        assert games[0]["saves"] == 23
        assert games[0]["save_pct"] == 0.92
        assert games[0]["opponent"] == "TOR"
        assert games[0]["home_away"] == "home"
        # Skater-only fields always null on a goalie's game entry.
        assert games[0]["goals"] is None
        assert games[0]["points"] is None


class TestComputeAndWritePlayerMetricsIntegration:
    def test_end_to_end_against_fixtures_including_real_dach_trade_case(self, tmp_data_dir: Path) -> None:
        source = NHLFixtureSource(FIXTURE_DIR)
        ingest_result = ingest_team_games(source, team="DET")
        refresh_league_peers(source, season=ingest_result.season)
        # check_completeness=False: these fixtures deliberately pair a
        # one-game games/ directory with real, full-season peer totals
        # for the same players (see this function's own docstring) --
        # the reconciliation invariant is tested on its own terms in
        # test_completeness.py, with purpose-built, self-consistent
        # inputs.
        result = compute_and_write_player_metrics(
            source=source,
            team="DET",
            season=ingest_result.season,
            data_source="fixtures",
            check_completeness=False,
        )

        assert result.skater_count == 5
        # Only 2 of the 3 fixture goalies (Postava, Tarasov) actually
        # appear in the single ingested DET boxscore; Markstrom is in
        # the league-wide peer table but not in this team's game file.
        assert result.goalie_count == 2

        dach_path = player_doc_path("nhl", 8481523)
        assert dach_path.exists()

        dach_doc = json.loads(dach_path.read_text())
        validate_document(dach_doc, "player_metrics.schema.json")

        # Real observed trade case: season totals are MTL,DET (all-team,
        # matching the peer table) but this pipeline only ever ingested
        # his 1 real DET game, so the trend is scoped to exactly that.
        assert dach_doc["team"] == "MTL,DET"
        assert dach_doc["multi_team_season"] is True
        assert dach_doc["games_played_with_team"] == 1
        assert dach_doc["games_played_season_all_teams"] == 31

        # 1 game with Detroit is nowhere near a 10-game rolling window --
        # every trend-bearing stat should say so honestly rather than
        # compute a "no clear change" label from a single game.
        for stat in dach_doc["stats"]:
            assert stat["trend"]["status"] in ("insufficient_games", "not_applicable")
            assert stat["trend"]["direction"] is None

        # Career baseline: a real one-time fetch+write happened for
        # Dach (career_skater_summary/realtime_8481523.json fixtures --
        # his real, qualifying, multi-team CHI/MTL/DET career), using
        # the exact same playerId he appears under in the boxscore
        # fixture -- confirming the end-to-end wiring, not just the unit
        # math tested separately in test_career.py.
        career_path = career_doc_path("nhl", ingest_result.season, 8481523)
        assert career_path.exists()
        career_doc = json.loads(career_path.read_text())
        assert career_doc["status"] == "ok"
        assert career_doc["role"] == "skater"
        assert 20262027 not in career_doc["prior_seasons_included"]
        points_career = next(s for s in dach_doc["stats"] if s["key"] == "points_per_60")["career"]
        assert points_career["status"] in ("ok", "insufficient_power")
        assert points_career["prior_games"] == career_doc["prior_games"]

    def test_end_to_end_raymond_last10_window_and_per_game_stats(self, tmp_data_dir: Path) -> None:
        # Real case from the owner's 2026-12-17 "Raymond last-10 window"
        # investigation: against the committed fixtures, exactly ONE real
        # DET regular-season game has ever been ingested (the other two
        # schedule_det.json rows are preseason, gameType 1, correctly
        # excluded by list_finished_games) -- so EVERY player's rolling
        # window, Raymond included, has only 1 game in it, not 10. This
        # pins that down for real so a future change can't silently widen
        # or narrow "last 10 games" without a test noticing, and verifies
        # the new per-game stats end to end against independently
        # hand-computed numbers (see also test_rates.py's
        # TestKnownRealExample for the same numbers verified at the
        # ratio_of_sums layer alone).
        source = NHLFixtureSource(FIXTURE_DIR)
        ingest_result = ingest_team_games(source, team="DET")
        refresh_league_peers(source, season=ingest_result.season)
        # check_completeness=False: see the other integration test above.
        compute_and_write_player_metrics(
            source=source,
            team="DET",
            season=ingest_result.season,
            data_source="fixtures",
            check_completeness=False,
        )

        raymond_doc = json.loads(player_doc_path("nhl", 8482078).read_text())
        validate_document(raymond_doc, "player_metrics.schema.json")

        assert raymond_doc["name"] == "Lucas Raymond"
        assert raymond_doc["games_played_with_team"] == 1
        assert raymond_doc["games_played_season_all_teams"] == 32

        # "Last 10 games" = his own last up-to-10 games with this team,
        # explicitly reported as having fewer than 10 -- never silently
        # implying a full window.
        window = raymond_doc["last10_window"]
        assert window["games_count"] == 1
        assert window["is_full_window"] is False
        assert window["start_date"] == window["end_date"] == "2026-12-12"

        points_per_60 = next(s for s in raymond_doc["stats"] if s["key"] == "points_per_60")
        points_per_game = next(s for s in raymond_doc["stats"] if s["key"] == "points_per_game")

        # Season totals: 30 points / 32 games, 38140 total TOI seconds
        # (1191.875 * 32 -- skater_summary.json's real timeOnIcePerGame,
        # in SECONDS) -- independently hand-computed, matching both the
        # per-60 and the new per-game season value.
        assert raymond_doc["min_sample"]["actual"] == 38140
        assert points_per_60["season_value"] == 2.832  # 30*3600/38140
        assert points_per_game["season_value"] == 0.938  # 30/32, rounded

        # Each stat's rank/status comes from its OWN computation, not a
        # copy of the other's -- they happen to agree here (both draw
        # from the same 5-player fixture pool and Raymond is top-heavy on
        # both), but they are genuinely separate percentile lookups
        # against separate pools (see forward_pools["points_per_60"] vs.
        # forward_pools["points_per_game"]), not the same number twice.
        assert points_per_60["status"] == points_per_game["status"] == "ranked"
        assert points_per_60["percentile"] == points_per_game["percentile"] == 83.3

        for key in ("shots_per_game", "hits_per_game", "blocked_shots_per_game"):
            stat = next(s for s in raymond_doc["stats"] if s["key"] == key)
            assert stat["status"] == "ranked"
            assert stat["season_value"] is not None
            # Rolling window = season-with-team here (both are the same
            # single game), and the trend is honestly "not enough games
            # yet" rather than a direction computed from n=1.
            assert stat["trend"]["rolling_games_count"] == 1
            assert stat["trend"]["status"] == "insufficient_games"
            assert stat["trend"]["direction"] is None

    def test_missing_peer_row_raises_instead_of_silently_skipping(self, tmp_data_dir: Path) -> None:
        source = NHLFixtureSource(FIXTURE_DIR)
        ingest_result = ingest_team_games(source, team="DET")
        # Deliberately skip refresh_league_peers so the peer tables don't
        # exist at all -- compute_and_write_player_metrics should fail
        # loudly (file not found) rather than produce an empty/partial
        # result silently.
        with pytest.raises(FileNotFoundError):
            compute_and_write_player_metrics(
                source=source, team="DET", season=ingest_result.season, data_source="fixtures"
            )


class TestShotZonesEndToEnd:
    """Real wiring check (Phase 2, shot-location task, 2026-12-22):
    ingest_team_shots + compute_and_write_player_metrics together should
    produce a real, non-empty shot_zones block on a player's doc, using
    the same real, trimmed play-by-play fixture every other shot test in
    tests/test_shots.py reads. Without ingest_team_shots having run
    first (every OTHER test in this file), shot_zones correctly falls
    back to "no_shots_recorded" -- covered by the full suite passing
    unchanged elsewhere; this class is the one place that exercises the
    "shots WERE ingested" path end to end.
    """

    def _run(self, tmp_data_dir: Path) -> None:
        source = NHLFixtureSource(FIXTURE_DIR)
        ingest_result = ingest_team_games(source, team="DET")
        ingest_team_shots(source, team="DET")
        refresh_league_peers(source, season=ingest_result.season)
        # check_completeness=False: see the other integration tests above
        # -- the committed fixtures deliberately pair one trimmed game
        # with real, full-season peer totals for the same players.
        compute_and_write_player_metrics(
            source=source,
            team="DET",
            season=ingest_result.season,
            data_source="fixtures",
            check_completeness=False,
        )

    def test_skater_with_real_shots_gets_a_real_zone_breakdown(self, tmp_data_dir: Path) -> None:
        # Andrew Copp (8477429) takes real shot-on-goal/missed-shot
        # attempts in the trimmed fixture (see tests/test_shots.py's
        # fixture notes).
        self._run(tmp_data_dir)
        with player_doc_path("nhl", 8477429).open() as f:
            doc = json.load(f)
        shot_zones = doc["shot_zones"]
        assert shot_zones["status"] == "ok"
        assert shot_zones["total_shots"] > 0
        assert sum(z["shots"] for z in shot_zones["zones"]) == shot_zones["total_shots"]
        assert all(0 <= z["share_of_shots"] <= 1 for z in shot_zones["zones"])

    def test_goalie_with_real_shots_faced_gets_a_real_zone_breakdown(self, tmp_data_dir: Path) -> None:
        # Daniil Tarasov (8480193) faces real shots in the trimmed
        # fixture, including the one real goal against.
        self._run(tmp_data_dir)
        with player_doc_path("nhl", 8480193).open() as f:
            doc = json.load(f)
        shot_zones = doc["shot_zones"]
        assert shot_zones["status"] == "ok"
        assert shot_zones["total_shots_faced"] > 0
        assert sum(z["goals_against"] for z in shot_zones["zones"]) >= 1
        # insight status is always one of the documented enum values --
        # with this little real data, "too_few_shots_to_call" is the
        # honest expectation, never a fabricated zone claim.
        assert shot_zones["insight"]["status"] in ("ok", "too_few_shots_to_call")
