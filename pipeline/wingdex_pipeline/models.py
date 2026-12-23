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


@dataclass(frozen=True)
class ShotEvent:
    """One shot attempt (on goal, missed, blocked, or a goal), normalized
    so the shooter's team always attacks the same direction -- see
    sources/nhl.py's `normalize_shot_coords`/sources/pwhl.py's
    equivalent for the per-league flip logic (docs/DATA-SOURCES.md
    1.10.4 for NHL's explicit-field flip, 2.12.3 for PWHL's empirical,
    goal-anchored one -- not yet implemented, see 2.13). `x`/`y` are the
    RAW coordinates exactly as the source returned them (kept for
    provenance/debugging); `x_norm`/`y_norm` are what every zone lookup
    and rink-map render uses. `zone` is looked up from
    `config/leagues.json`'s per-league `shot_zones` against the
    normalized coordinates -- never hardcoded here, so the zone map can
    be retuned without touching this model.

    **`x_norm`/`y_norm`/`zone` are nullable (PWHL Phase 1, 2026-12-23,
    docs/DATA-SOURCES.md 2.13): PWHL has no per-period attacking-
    direction field and no reliable empirical derivation built yet
    (2.12.3), so its shots are stored UNNORMALIZED -- `x`/`y` carry the
    real raw coordinates, and `x_norm`/`y_norm`/`zone` are `None` rather
    than a guess.** `capabilities.shot_location` gates every zone-based
    read (metrics/shots.py's zone functions are never called against a
    shot with a `None` zone); `capabilities.shot_events` gates the
    orientation-free `shot_summary` (metrics/shots.py's
    `shots_by_strength_state`) that works for either shape. NHL always
    provides real `x_norm`/`y_norm`/`zone` (non-null) -- this widening
    is backward compatible, not a behavior change for NHL.

    `shot_quality` is PWHL's own shot-danger label
    (`shot_quality_description`, e.g. "Quality on net" -- docs/
    DATA-SOURCES.md 2.12.1) when the source provides one; `None` for
    NHL (which has no such field) and for any PWHL event where it's
    absent. Not used for zone/location -- a shot-quality label, not a
    net-relative coordinate (docs/DATA-SOURCES.md 1.10.3/2.12.2 already
    confirmed neither league exposes where IN the net a shot was aimed).

    Shootout attempts are deliberately excluded upstream (not
    represented by this class at all) -- a shootout is a fundamentally
    different 1-on-1 context, not a sample of a player's normal shot
    profile, and mixing the two would quietly distort both a skater's
    shot-location picture and a goalie's zone-based save-percentage
    read.
    """

    game_id: int
    game_date: str
    period: int
    time_in_period: str  # "MM:SS" elapsed in that period, source format
    shooter_id: int
    shooter_team: str
    goalie_id: int | None  # None only for a true empty-net shot
    blocker_id: int | None  # set only for outcome == "block"
    x: float
    y: float
    x_norm: float | None  # None when orientation isn't derived (PWHL Phase 1)
    y_norm: float | None
    zone: str | None
    shot_type: str | None
    outcome: str  # "goal" | "save" | "miss" | "block"
    strength_state: str  # "ev" | "pp" | "pk" | "other"
    shot_quality: str | None = None  # PWHL shot_quality_description; None for NHL

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GameShotsDocument:
    """One finished game's shot events for one team's perspective --
    mirrors `GamePlayerStatsDocument`'s per-game, per-team-we-follow
    shape and provenance fields, stored separately
    (`data/<league>/<team>/shots/<gameId>.json`) rather than merged
    into the games/ document, since not every schema-version bump that
    touches shots needs to touch the (larger, more central) game stats
    document and vice versa.

    `shots` includes shots BY players on `team` AND shots AGAINST
    `team` (i.e. every shot in the game) -- a single finished game only
    ever needs fetching once regardless of which of the two teams'
    players we end up building zone summaries for, and Detroit's
    opponent's shooters/goalie are needed anyway to compute the "team
    average" a goalie's own zone read is compared against in
    metrics/shots.py.

    `scorer_on_ice_goals_checked`/`scorer_on_ice_goals_matched`/
    `line_attribution_reliable` (PWHL Phase 1, 2026-12-23, docs/
    DATA-SOURCES.md 2.13): PWHL's shot events carry no independent
    strength-state field (unlike NHL's authoritative `situationCode`),
    so every PWHL shot's strength tag -- and every trio-attribution
    window `metrics/line_effectiveness.py` builds from this game's
    shots -- depends on this game's own shift data actually lining up
    with its play-by-play clock. `ingest.py`'s PWHL shot ingestion
    checks this directly: for every real goal in the game, is the
    scorer actually on the ice (per the already-ingested shift
    intervals) at that goal's own elapsed second? `_checked`/`_matched`
    record the real counts (0/0 when there were no goals to check, or
    no shift data at all for this game -- vacuously "reliable", never a
    guessed failure); `line_attribution_reliable` is False when the hit
    rate falls below `ingest.py`'s own threshold, in which case this
    game's shots are still written (its goal/shot/block TOTALS are
    independently validated against the box score and don't depend on
    shift alignment at all) but `metrics/line_effectiveness.py` excludes
    it from the trio-attribution qualifying set specifically -- "marked
    unavailable for line stats," per the task this was built under, not
    for the simpler per-player shot table. **Always `0`/`0`/`True` for
    NHL** -- NHL's strength tagging comes from `situationCode`
    independently of shift data (sources/nhl.py's `_strength_state`),
    so this check was never needed there; the defaults mean "not
    applicable," not "passed a check that ran."
    """

    league: str
    game_id: int
    team: str
    source_endpoint: str
    fetched_at: str
    raw_response_hash: str
    shots: list[ShotEvent]
    scorer_on_ice_goals_checked: int = 0
    scorer_on_ice_goals_matched: int = 0
    line_attribution_reliable: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "league": self.league,
            "game_id": self.game_id,
            "team": self.team,
            "source_endpoint": self.source_endpoint,
            "fetched_at": self.fetched_at,
            "raw_response_hash": self.raw_response_hash,
            "scorer_on_ice_goals_checked": self.scorer_on_ice_goals_checked,
            "scorer_on_ice_goals_matched": self.scorer_on_ice_goals_matched,
            "line_attribution_reliable": self.line_attribution_reliable,
            "shots": [s.to_dict() for s in self.shots],
        }


@dataclass(frozen=True)
class ShiftInterval:
    """One continuous on-ice shift for one skater, in one period.
    Goalies are deliberately excluded upstream (see sources/nhl.py's
    `exclude_goalie_ids`/sources/pwhl.py's equivalent) -- deployment
    analysis only ever concerns skater-to-skater ice-time overlap.

    `start_seconds`/`end_seconds` are elapsed-in-period seconds (0 at
    that period's opening faceoff), never an absolute cross-period
    clock -- see metrics/deployment.py's module docstring for why
    period-local math sidesteps needing to know any period's exact
    length (OT length varies by league/season/rule and is never
    guessed here; every computation that spans periods sums
    already-computed per-period results instead of building one
    whole-game timeline).

    `player_id` is the REAL numeric id for the team this pipeline
    tracks (DET), always -- that's what every join against
    player-metrics docs needs. For the OPPONENT, it's the real id
    when the source naturally provides one (NHL's shiftcharts API,
    every PWHL source), or None when it doesn't (NHL's HTML-report
    fallback has no numeric id for the side it can't cross-reference
    against an already-known roster -- see 1.10.2/the new HTML-report
    notes in docs/DATA-SOURCES.md). This is never a problem for
    correctness: opponent shifts are only ever used in aggregate (a
    per-second skater COUNT, for the strength-state sweep), never
    individually -- this pipeline never computes an opponent's own
    linemates.
    """

    game_id: int
    period: int
    team: str  # team code, e.g. "DET" or the opponent's own code
    is_tracked_team: bool
    player_id: int | None
    jersey_number: int | None
    start_seconds: int
    end_seconds: int
    duration_seconds: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GameShiftsDocument:
    """One finished game's skater shift intervals, BOTH teams -- same
    "fetch once, both sides included" shape as `GameShotsDocument`
    (see its docstring) and stored the same way, separately from the
    base game document: `data/<league>/<team>/shifts/<gameId>.json`.

    `source` records which real endpoint actually produced this
    game's shifts: NHL is `shiftchart_api` when the primary endpoint
    has published rows for this game yet, `html_report` when it
    hasn't (see docs/DATA-SOURCES.md 1.10.2's ~3-4 week lag finding);
    PWHL is always `gameshifts`. `reconciliation_max_diff_seconds` is
    the largest per-player discrepancy found, this game, between
    summed shift duration and that player's own already-ingested
    boxscore TOI, for the TRACKED team's own skaters only (the only
    players we have an independent TOI figure to check against) -- a
    game whose worst mismatch exceeds
    metrics/deployment.py's RECONCILIATION_TOLERANCE_SECONDS is never
    written at all; the caller marks that game's shifts unavailable
    rather than persist an unreconciled document.
    """

    league: str
    game_id: int
    team: str
    source: str
    source_endpoint: str
    fetched_at: str
    raw_response_hash: str
    reconciliation_max_diff_seconds: int
    shifts: list[ShiftInterval]

    def to_dict(self) -> dict[str, Any]:
        return {
            "league": self.league,
            "game_id": self.game_id,
            "team": self.team,
            "source": self.source,
            "source_endpoint": self.source_endpoint,
            "fetched_at": self.fetched_at,
            "raw_response_hash": self.raw_response_hash,
            "reconciliation_max_diff_seconds": self.reconciliation_max_diff_seconds,
            "shifts": [s.to_dict() for s in self.shifts],
        }


@dataclass(frozen=True)
class BioFields:
    """Height/weight/handedness task (2026-12-23) -- shared by both
    `sources/nhl.py` (roster/landing, one combined `shootsCatches`
    field) and `sources/pwhl.py` (`profile`, separate `shoots`/`catches`
    fields merged into this same one) so `metrics/bio.py` can handle
    both leagues without caring which source produced a given value.
    All three are independently nullable -- see each source module's
    own parsing-function docstring for exactly when/why a field comes
    back `None` for a real player.
    """

    height_in: int | None
    weight_lb: int | None
    shoots_catches: str | None
