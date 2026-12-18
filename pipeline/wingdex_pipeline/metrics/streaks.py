"""Point streaks: consecutive games a skater APPEARED IN with at least one
point. A pure function of a player's own per-game point totals, already in
chronological order, over every game he's played with this team this
season -- not just the last `ROLLING_WINDOW_GAMES` (10) window
`metrics/trend.py` uses elsewhere. See docs/METRICS.md "Point streaks" for
the plain-language writeup.

**A streak only ever counts games this player actually appeared in.**
Games he didn't appear in neither extend nor break it -- but that rule
needs no special-casing here, because `games` (normally
`player_metrics.own_games`, built by `collect_player_game_rows` from this
team's ingested game documents) only ever contains rows for games this
player actually dressed and played in to begin with. A missed game
(healthy scratch, injury, call-up gap, a game before he was on the roster)
simply has no row at all in this list, so it's invisible to the scan by
construction -- the exact same basis `metrics/trend.py`'s
`own_games[-ROLLING_WINDOW_GAMES:]` rolling window already relies on.

Three facts are computed, all purely descriptive (no noise gating, no
percentile, no trend/career comparison -- a streak is a plain count of
consecutive games, not a rate, so none of those machineries apply):

- **Current point streak**: how many of this player's most recent games,
  counting backward, each had at least one point, plus the goals/assists/
  points totals over that run and the date it started. Zero (not missing)
  if his most recent game had no point.
- **Longest point streak this season**: the single longest such run
  anywhere in the season so far, which may or may not be the current one.
- **Current pointless streak**: the mirror image of the current point
  streak -- how many of his most recent games, counting backward, each had
  zero points. Exactly one of "current point streak" / "current pointless
  streak" is ever nonzero (both are zero only when `games` is empty).

`CurrentPointStreak.has_multipoint_game` is NOT part of the public JSON
shape (see `to_dict`/player_metrics.py's schema) -- it's an internal fact
this module itself needs for `streak_on_fire_qualifies` (PWHL's streak-form
rule requires a multi-point game somewhere in the current streak; NHL's
does not -- see config/leagues.json's `streak_form` and
`docs/DATA-SOURCES.md`/the owner's brief for the exact rule).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

STATUS_OK = "ok"
STATUS_NOT_APPLICABLE = "not_applicable"


def _had_point(game: dict[str, Any]) -> bool:
    return (game.get("points") or 0) >= 1


@dataclass(frozen=True)
class CurrentPointStreak:
    games: int
    goals: int
    assists: int
    points: int
    start_date: str | None
    # Internal-only (see module docstring) -- never serialized to the
    # player doc's `streaks` block.
    has_multipoint_game: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "games": self.games,
            "goals": self.goals,
            "assists": self.assists,
            "points": self.points,
            "start_date": self.start_date,
        }


@dataclass(frozen=True)
class LongestPointStreak:
    games: int
    start_date: str | None
    end_date: str | None

    def to_dict(self) -> dict[str, Any]:
        return {"games": self.games, "start_date": self.start_date, "end_date": self.end_date}


@dataclass(frozen=True)
class CurrentPointlessStreak:
    games: int

    def to_dict(self) -> dict[str, Any]:
        return {"games": self.games}


@dataclass(frozen=True)
class StreaksResult:
    status: str  # "ok" | "not_applicable"
    current_point_streak: CurrentPointStreak | None
    longest_point_streak: LongestPointStreak | None
    current_pointless_streak: CurrentPointlessStreak | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "current_point_streak": (
                self.current_point_streak.to_dict() if self.current_point_streak else None
            ),
            "longest_point_streak": (
                self.longest_point_streak.to_dict() if self.longest_point_streak else None
            ),
            "current_pointless_streak": (
                self.current_pointless_streak.to_dict() if self.current_pointless_streak else None
            ),
        }


def not_applicable_streaks() -> StreaksResult:
    """Goalies never get a point streak -- same "always present, null
    sub-blocks" convention `metrics/style.py`'s `not_applicable_style`
    already established for the goalie-has-no-style case.
    """
    return StreaksResult(STATUS_NOT_APPLICABLE, None, None, None)


def compute_point_streaks(games: list[dict[str, Any]]) -> StreaksResult:
    """`games` must already be this player's own games this season with
    this team, in chronological order (oldest first) -- same ordering and
    scoping as `player_metrics.own_games` everywhere else in this
    pipeline. An empty list is a valid (if defensive -- doesn't happen in
    production, since a player doc is only ever built for someone with at
    least one game) input, and returns all-zero streaks, never an error.
    """
    if not games:
        return StreaksResult(
            STATUS_OK,
            CurrentPointStreak(0, 0, 0, 0, None, has_multipoint_game=False),
            LongestPointStreak(0, None, None),
            CurrentPointlessStreak(0),
        )

    # Current point streak: consecutive games with >=1 point, scanning
    # back from the most recent game. Zero (current_games stays empty) if
    # the latest game itself had no point.
    current_games: list[dict[str, Any]] = []
    for game in reversed(games):
        if _had_point(game):
            current_games.append(game)
        else:
            break
    current_games.reverse()
    current_point_streak = CurrentPointStreak(
        games=len(current_games),
        goals=sum(g.get("goals") or 0 for g in current_games),
        assists=sum(g.get("assists") or 0 for g in current_games),
        points=sum(g.get("points") or 0 for g in current_games),
        start_date=current_games[0]["game_date"] if current_games else None,
        has_multipoint_game=any((g.get("points") or 0) >= 2 for g in current_games),
    )

    # Current pointless streak: the mirror image -- consecutive games
    # with zero points, scanning back from the most recent game. Zero if
    # the latest game had a point (current_point_streak and
    # current_pointless_streak are never both nonzero at once).
    pointless_games: list[dict[str, Any]] = []
    for game in reversed(games):
        if not _had_point(game):
            pointless_games.append(game)
        else:
            break
    current_pointless_streak = CurrentPointlessStreak(games=len(pointless_games))

    # Longest point streak this season: the longest run of consecutive
    # games (in season order) with >=1 point, anywhere -- not necessarily
    # the current one (a player can be in a pointless stretch right now
    # after a long hot run earlier in the season).
    best_len = 0
    best_start_idx = 0
    run_len = 0
    run_start_idx = 0
    for idx, game in enumerate(games):
        if _had_point(game):
            if run_len == 0:
                run_start_idx = idx
            run_len += 1
            if run_len > best_len:
                best_len = run_len
                best_start_idx = run_start_idx
        else:
            run_len = 0
    if best_len > 0:
        longest_point_streak = LongestPointStreak(
            games=best_len,
            start_date=games[best_start_idx]["game_date"],
            end_date=games[best_start_idx + best_len - 1]["game_date"],
        )
    else:
        longest_point_streak = LongestPointStreak(0, None, None)

    return StreaksResult(STATUS_OK, current_point_streak, longest_point_streak, current_pointless_streak)


def streak_on_fire_qualifies(
    current_point_streak: CurrentPointStreak,
    *,
    on_fire_min_streak_games: int,
    require_multipoint_game_in_streak: bool,
) -> bool:
    """Does this player's CURRENT point streak alone qualify a last-10
    "on fire" tag, per this league's `streak_form` config
    (`config/leagues.json`)? Two independent conditions, both required:

    - The streak must have reached `on_fire_min_streak_games` -- NHL sets
      this high (5) since a plain per-60 rate test already exists there;
      PWHL sets it to 1 (any current point streak at all) since PWHL has
      no per-game skater TOI and so no per-60 rate test to fall back on
      -- see `docs/DATA-SOURCES.md` section 2/2.9 and the owner's brief.
    - If `require_multipoint_game_in_streak` (PWHL only), at least one
      game WITHIN the current streak must itself have been a multi-point
      (>=2 point) game -- not necessarily the first game of the streak.
      Verified against the owner's synthetic sequences: for points-per-game
      sequences oldest-to-newest, [2, 1] qualifies (streak of 2, includes
      the 2-point game), [1, 1, 1] does not (streak of 3, no multi-point
      game anywhere in it), [2, 1, 0, 1] does not (the 0 breaks the
      streak back down to just the trailing [1], which has no multi-point
      game), and [1, 2, 1] qualifies (streak of 3, the middle game is
      multi-point even though it isn't the streak's first game).
    """
    if current_point_streak.games < on_fire_min_streak_games:
        return False
    if require_multipoint_game_in_streak and not current_point_streak.has_multipoint_game:
        return False
    return True
