from __future__ import annotations

from wingdex_pipeline.metrics.rates import (
    SKATER_RATE_SPECS,
    giveaway_takeaway_diff_sum,
    ratio_of_sums,
    raw_sum,
)


class TestRatioOfSums:
    def test_uneven_toi_uses_ratio_of_sums_not_average_of_rates(self) -> None:
        # This is the test the owner explicitly asked for: with uneven TOI
        # across games, ratio-of-sums and average-of-per-game-rates give
        # DIFFERENT answers, and only ratio-of-sums is correct.
        #
        # Game A: 1 point in 600s (10 min) -> per-game rate = 6.0 pts/60
        # Game B: 1 point in 3600s (60 min) -> per-game rate = 1.0 pts/60
        #
        # average-of-rates = (6.0 + 1.0) / 2 = 3.5   <- WRONG if used
        # ratio-of-sums   = (1+1) / ((600+3600)/3600) = 2 / 1.1667 = 1.714
        games = [
            {"points": 1, "toi_seconds": 600},
            {"points": 1, "toi_seconds": 3600},
        ]
        spec = SKATER_RATE_SPECS["points_per_60"]
        result = ratio_of_sums(games, spec)
        assert result == 1.714
        wrong_average_of_rates = 3.5
        assert result != wrong_average_of_rates

    def test_empty_games_returns_none(self) -> None:
        spec = SKATER_RATE_SPECS["points_per_60"]
        assert ratio_of_sums([], spec) is None

    def test_zero_total_denominator_returns_none_not_division_error(self) -> None:
        games = [{"points": 1, "toi_seconds": 0}, {"points": 2, "toi_seconds": 0}]
        spec = SKATER_RATE_SPECS["points_per_60"]
        assert ratio_of_sums(games, spec) is None

    def test_missing_fields_treated_as_zero_contribution(self) -> None:
        # A game dict missing a numerator field (e.g. "points" absent)
        # contributes 0 to that game's numerator, not a crash.
        games = [{"toi_seconds": 600}, {"points": 2, "toi_seconds": 600}]
        spec = SKATER_RATE_SPECS["points_per_60"]
        # total points = 0 + 2 = 2, total toi = 1200s = 1/3 hour -> 2/(1/3)=6.0
        assert ratio_of_sums(games, spec) == 6.0

    def test_hits_per_60_and_blocked_shots_per_60_are_separate_rates(self) -> None:
        # Split into two separately-ranked activity stats (2026-12-17
        # change) -- each sums its own single numerator field, not a
        # combined hits+blocks total.
        games = [{"hits": 2, "blocked_shots": 1, "toi_seconds": 1200}]
        hits_spec = SKATER_RATE_SPECS["hits_per_60"]
        blocks_spec = SKATER_RATE_SPECS["blocked_shots_per_60"]
        # 2 / (1200/3600) = 2 / (1/3) = 6.0
        assert ratio_of_sums(games, hits_spec) == 6.0
        # 1 / (1200/3600) = 1 / (1/3) = 3.0
        assert ratio_of_sums(games, blocks_spec) == 3.0


class TestKnownRealExample:
    """Regression test against a real player's real season totals (owner
    requested this explicitly during the 2026-12-17 points/60
    verification pass): Lucas Raymond, 20262027 season, from the
    committed league_capabilities/skater_summary fixture --
    pipeline/tests/fixtures/nhl/skater_summary.json's raymond row has
    gamesPlayed=32, points=30, timeOnIcePerGame=1191.875 (seconds,
    confirmed against docs/DATA-SOURCES.md -- NHL's skater/summary
    report gives per-game TOI in SECONDS, not minutes, unlike the
    per-game boxscore's own "MM:SS" string that sources/nhl.py parses
    separately). Total season TOI = 1191.875 * 32 = 38140 seconds exactly
    -- this also matches the real data/nhl/players/8482078.json's
    min_sample.actual=38140.

    This pins the EXACT expected points_per_60 so a future seconds/minutes
    mixup (e.g. someone "fixing" a TOI field to look like minutes, or
    swapping SECONDS_PER_HOUR for 60) fails loudly here instead of only
    producing a subtly-wrong percentile three layers away.
    """

    RAYMOND_SEASON_POINTS = 30
    RAYMOND_SEASON_TOI_SECONDS = 38140  # 1191.875 * 32, seconds (not minutes)
    RAYMOND_SEASON_GAMES = 32

    def test_points_per_60_matches_hand_computed_value_from_seconds(self) -> None:
        games = [{"points": self.RAYMOND_SEASON_POINTS, "toi_seconds": self.RAYMOND_SEASON_TOI_SECONDS}]
        spec = SKATER_RATE_SPECS["points_per_60"]
        result = ratio_of_sums(games, spec)
        # 30 * 3600 / 38140 = 2.83168... -> rounded to 3 places by
        # ratio_of_sums, matching the real player doc's season_value.
        assert result == 2.832
        # A seconds/minutes mixup would be off by a factor of 60 in one
        # direction: computing this as if toi_seconds were already
        # minutes (i.e. dividing by 60 again) would give a wildly
        # different, much smaller number -- assert we're nowhere near it.
        minutes_mixup_value = round(
            self.RAYMOND_SEASON_POINTS * 3600 / (self.RAYMOND_SEASON_TOI_SECONDS * 60), 3
        )
        assert result != minutes_mixup_value
        assert minutes_mixup_value < 0.1  # sanity: confirms the mixup really is way off

    def test_points_per_game_matches_hand_computed_value_from_games(self) -> None:
        # The per-game counterpart (2026-12-17 addition): GAMES as the
        # exposure, not TOI seconds -- a completely different denominator
        # field (game_count), so this also guards against the two rate
        # families' denominators getting crossed.
        games = [
            {"points": self.RAYMOND_SEASON_POINTS, "game_count": self.RAYMOND_SEASON_GAMES}
        ]
        spec = SKATER_RATE_SPECS["points_per_game"]
        result = ratio_of_sums(games, spec)
        # 30 / 32 = 0.9375 -> rounded to 3 places; matches the real NHL
        # API's own precomputed "pointsPerGame": 0.9375 field for Raymond,
        # an independent cross-check that this isn't just internally
        # self-consistent but actually right.
        assert result == 0.938


class TestRawSum:
    def test_sums_a_single_field(self) -> None:
        games = [{"takeaways": 1}, {"takeaways": 3}]
        assert raw_sum(games, "takeaways") == 4

    def test_empty_games_returns_none(self) -> None:
        assert raw_sum([], "takeaways") is None

    def test_any_missing_value_returns_none(self) -> None:
        games = [{"takeaways": 1}, {}]
        assert raw_sum(games, "takeaways") is None


class TestGiveawayTakeawayDiffSum:
    def test_computes_signed_differential(self) -> None:
        games = [
            {"takeaways": 2, "giveaways": 5},
            {"takeaways": 1, "giveaways": 3},
        ]
        # takeaways=3, giveaways=8 -> diff = 3 - 8 = -5
        assert giveaway_takeaway_diff_sum(games) == -5

    def test_empty_window_returns_none(self) -> None:
        # "a player with no games in the last 10" -- the rolling window
        # function itself must handle this gracefully, even though
        # player_metrics.py never calls it for a player with zero games
        # (such a player never appears in collect_player_game_rows).
        assert giveaway_takeaway_diff_sum([]) is None
