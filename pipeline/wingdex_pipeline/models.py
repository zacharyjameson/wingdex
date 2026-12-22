"""Typed records for derived data, and the handful of pure helper
functions (TOI string parsing, per-60 rate math) that are easy to get
subtly wrong and worth testing in isolation.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


def parse_mmss_to_seconds(value: str | None) -> int | None:
    """Parse a boxscore-style "MM:SS" time-on-ice string into seconds.

    Returns None for None/empty input (a player who didn't play, or a
    league/granularity that doesn't report game-level TOI at all).
    """
    if value is None or value == "":
        return None
    parts = value.split(":")
    if len(parts) != 2:
        raise ValueError(f"Unexpected TOI format (expected MM:SS): {value!r}")
    minutes_str, seconds_str = parts
    minutes = int(minutes_str)
    seconds = int(seconds_str)
    if not (0 <= seconds < 60):
        raise ValueError(f"Unexpected seconds component in TOI {value!r}")
    return minutes * 60 + seconds


def per_60(total: float | None, toi_seconds: int | None) -> float | None:
    """Rate per 60 minutes of ice time. None if TOI is unknown or zero --
    never divide by zero, and never silently treat "no TOI data" as "zero
    rate", which would be a different, wrong claim.
    """
    if total is None or toi_seconds is None or toi_seconds <= 0:
        return None
    hours_equivalent = toi_seconds / 3600.0
    return round(total / hours_equivalent, 3)


@dataclass(frozen=True)
class SkaterGameStat:
    player_id: int
    name: str
    sweater_number: int | None
    position: str
    position_group: str
    goals: int
    assists: int
    points: int
    plus_minus: int
    pim: int
    shots_on_goal: int
    hits: int
    blocked_shots: int
    giveaways: int | None
    takeaways: int | None
    faceoff_win_pct: float | None
    toi_seconds: int | None
    shifts: int | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GoalieGameStat:
    player_id: int
    name: str
    sweater_number: int | None
    position: str
    shots_against: int
    saves: int
    goals_against: int
    save_pct: float | None
    toi_seconds: int | None
    decision: str | None
    starter: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GamePlayerStatsDocument:
    league: str
    season: str
    game_id: int
    game_date: str
    team: str
    opponent: str
    home_away: str
    source_endpoint: str
    fetched_at: str
    raw_response_hash: str
    skaters: list[SkaterGameStat]
    goalies: list[GoalieGameStat]
    # Phase C (PWHL gameshifts): whether this game's SKATER toi_seconds/
    # shifts values came from a real, successfully-fetched-and-parsed
    # shift source this run (True), or are honestly unavailable (False)
    # -- never guessed. Always True for NHL (its boxscore carries skater
    # TOI directly in the same call that builds this whole document --
    # see sources/nhl.py's parse_boxscore -- so there is no separate
    # fetch to fail). For PWHL, skater TOI comes from a SEPARATE
    # `?feed=modulekit&view=gameshifts` call, merged in after the base
    # document is built (see sources/pwhl.py's merge_shifts_into_game_document
    # and ingest.py's enrich_pwhl_games_with_shifts) -- a game starts
    # life with this False (and every skater's toi_seconds/shifts None,
    # the pre-existing honest default), then flips to True once a real
    # gameshifts response is parsed for it. A finished game is only ever
    # ATTEMPTED once (success or failure) -- see ingest.py's module
    # docstring -- so False here, once written, means "we tried and this
    # game's shift data is genuinely unavailable," not "not fetched yet."
    skater_toi_available: bool
    # Full fetch provenance for the gameshifts call specifically (None
    # for NHL, and None for a PWHL game whose shifts are unavailable) --
    # kept separate from this document's own source_endpoint/
    # raw_response_hash (which always describe the gamesummary/boxscore
    # fetch) so a reader can tell exactly which of the two calls a given
    # piece of data came from, same "stand on its own, no commit-history
    # lookup needed" reasoning the existing provenance fields were added
    # for (see this class's docstring history in schema_version.py).
    skater_toi_source_endpoint: str | None
    skater_toi_raw_response_hash: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "league": self.league,
            "season": self.season,
            "game_id": self.game_id,
            "game_date": self.game_date,
            "team": self.team,
            "opponent": self.opponent,
            "home_away": self.home_away,
            "source_endpoint": self.source_endpoint,
            "fetched_at": self.fetched_at,
            "raw_response_hash": self.raw_response_hash,
            "skater_toi_available": self.skater_toi_available,
            "skater_toi_source_endpoint": self.skater_toi_source_endpoint,
            "skater_toi_raw_response_hash": self.skater_toi_raw_response_hash,
            "skaters": [s.to_dict() for s in self.skaters],
            "goalies": [g.to_dict() for g in self.goalies],
        }


@dataclass(frozen=True)
class SkaterSeasonPeer:
    player_id: int
    name: str
    team: str
    position: str
    position_group: str
    games_played: int
    toi_seconds: int
    goals: int
    assists: int
    points: int
    shots: int
    hits: int | None
    blocked_shots: int | None
    giveaways: int | None
    takeaways: int | None
    faceoff_win_pct: float | None
    points_per_60: float | None
    shots_per_60: float | None
    hits_per_60: float | None
    blocked_shots_per_60: float | None
    takeaway_giveaway_diff: int | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GoalieSeasonPeer:
    player_id: int
    name: str
    team: str
    games_played: int
    wins: int
    losses: int
    ot_losses: int | None
    shots_against: int
    saves: int
    goals_against: int
    save_pct: float | None
    gaa: float | None
    shutouts: int
    toi_seconds: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
