"""Two cross-checks that a derived dataset actually reflects what it claims
to, independent of whether any individual fetch/write call "succeeded" --
owner-approved 2026-12-18, added specifically before the first real
`--source live` run of this pipeline, to catch silent data loss that a
per-call success/failure check alone would miss (a write that succeeds but
with the wrong/incomplete content is not something an HTTP status code or
a try/except around a fetch call can ever catch).

Both checks are deliberately **fail closed**: a mismatch raises
`CompletenessError` and aborts the whole run rather than publishing
partial or silently-wrong data. Neither check costs a network call -- both
work purely from data the pipeline has already fetched/written this run.

1. **Schedule completeness** (`check_schedule_completeness`): the set of
   finished, regular-season (gameType 2) game ids the schedule endpoint
   reports for this team must exactly match the set of game files actually
   sitting on disk under `data/<league>/<team>/games/` after ingestion.
   This does not re-derive "finished" with a second, independently-buggy
   definition -- it reuses `sources.nhl.list_finished_games`, the same
   function `ingest.py` itself uses to decide what to fetch -- the point is
   catching a *write-time* gap (a file that should exist but doesn't: a
   crash mid-loop, a permissions problem, a stale file left over from a
   team-abbreviation rename), not re-litigating what "finished" means.

2. **Per-player games-played reconciliation**
   (`check_player_games_reconciliation`): for every player who appears in
   at least one of this team's ingested per-game files, the number of
   those files where he actually played must equal the league-wide peer
   table's own `games_played` for him -- UNLESS his peer row's `team`
   field names more than one team this season (the existing
   `multi_team_season` signal, "MTL,DET" etc. -- see
   `metrics/player_metrics.py`'s module docstring on mid-season trades).
   That is the one documented exception: a traded player's season-wide
   `games_played` necessarily exceeds what we see in just this team's own
   boxscores, by construction, not by data loss. Every other player's two
   counts come from the exact same underlying games, counted two
   different ways (our own ingested boxscores vs. the league's own
   aggregate) -- they must agree, or something is wrong (a missed game, a
   row that silently lost its TOI, a peer table that's stale relative to
   what we've actually ingested).

   **"Actually played" is normally `toi_seconds > 0`** -- a player dressed
   as a healthy scratch or a backup goalie who never entered the game
   should not count as "played." Goalies (both leagues) and NHL skaters
   are filtered at ingest time so a row with falsy TOI never even reaches
   disk (see `sources/nhl.py`/`sources/pwhl.py`'s goalie-TOI filters and
   `docs/DATA-SOURCES.md` 1.2) -- for them, `toi_seconds > 0` and "row
   exists" are the same test.

   **PWHL skaters are the one real exception, confirmed live
   2026-12-30 (Jessica Adolfsson, player_id 215, game 398): a skater can
   be credited by the league's own peer table with an appearance for
   which our own per-game TOI is `None`, not `0` -- a genuine gap
   between PWHL's two independent feeds (`gamesummary`, which lists her
   in the lineup with a real, zero-ish box-score line, and `gameshifts`,
   which simply has no entry for her at all that game), not a parsing
   bug or a sign she didn't play.** `sources/pwhl.py`'s per-game skater
   row is written unconditionally from `gamesummary`'s own lineup
   (unlike a goalie row, never filtered on TOI at ingest) specifically
   because lineup presence, not shift-derived TOI, has always been this
   league's authoritative "did she appear" signal (the same signal used
   when `skater_game_level_toi` was `False`, Phase B) -- `gameshifts` is
   a second, valuable, but imperfect feed layered on top, not a
   replacement for it. `_own_games_played` therefore counts a skater's
   own row as "played" when EITHER `toi_seconds > 0` (the common,
   measured case) OR `toi_seconds is None` (an "appearance with unknown
   TOI" -- she's in our own per-game file at all, which for a PWHL
   skater only ever happens because `gamesummary` listed her). A
   confirmed, real `toi_seconds == 0` (she has a `gameshifts` entry, it
   just summed to zero -- never observed yet, but distinct and still
   excluded) is NOT given this exception and still does not count as
   played -- this narrowing applies only to the specific "no row at all
   in the shift feed" gap, never loosened further. This can never widen
   to goalies (whose zero/null-TOI rows are filtered out before they
   reach disk, so the `toi_seconds is None` branch is unreachable for
   them) or to NHL skaters (same filter). A player whose games-played
   count is wrong for any OTHER reason -- a missing game file, a peer
   table that's stale, a real data-loss bug -- still raises
   `CompletenessError` exactly as before; this exception only ever
   matches the one specific "appeared, TOI unknown" shape, not a general
   loosening of the check. See `check_player_games_reconciliation`'s own
   `flagged` return value for how every game this exception actually
   applies to gets surfaced (never silently) to logs and the refresh
   status file, and `metrics/player_metrics.py`'s `toi_unavailable_reason`
   for how the same game is flagged in the player's own document.

3. **Per-game team TOI plausibility** (`check_game_toi_plausibility`,
   Phase C): for a game whose skater TOI is actually available (PWHL's
   `gameshifts` fetch succeeded -- see `sources/pwhl.py` and
   `ingest.py`'s `enrich_pwhl_games_with_shifts`), this team's total
   summed skater `toi_seconds` for that game should be a plausible
   multiple of how long the game actually went. This pipeline has no
   independent "game length" field (it doesn't parse period/OT format),
   so it uses this SAME team's own goalie(s)' summed `toi_seconds` in
   that game as the proxy -- a goalie who plays the whole game (the
   common case) gives an exact game length; a goalie pull for an extra
   attacker would make the proxy a slight UNDERcount, which is fine for
   a plausibility check, not an exact one. With ~5 skaters at a time at
   full strength (4 on a penalty kill, up to 6 on a delayed penalty with
   the goalie pulled), total skater TOI should sit somewhere around
   4-6x the game-length proxy:
   - **`GAME_TOI_WARN_LOW_MULTIPLIER`/`GAME_TOI_WARN_HIGH_MULTIPLIER`
     (3.5x / 6.5x):** outside this band is a loud warning (printed, run
     continues) -- unusual (e.g. a very penalty-heavy game, or a goalie
     pulled for a long stretch), but not necessarily wrong.
   - **`GAME_TOI_HARD_LOW_MULTIPLIER`/`GAME_TOI_HARD_HIGH_MULTIPLIER`
     (2.0x / 9.0x):** outside THIS much wider band is almost certainly a
     real bug (wrong units, a dropped team's worth of skaters, a
     doubled response) rather than a benign on-ice-strength quirk, and
     raises `CompletenessError` -- fail closed rather than publish a
     total that's surely wrong.
   A game with no skater TOI available at all (fetch failed, or never
   attempted) is skipped by this check entirely -- there is nothing
   plausible or implausible to say about data that doesn't exist, and
   that gap is already reported loudly elsewhere (`ingest.py`'s
   unavailable-games list).

4. **Per-player season TOI reconciliation** (`check_toi_reconciliation`,
   Phase C): for a single-team-season player, the sum of this team's own
   per-game `toi_seconds` (only counted when every one of his games has
   it available -- see below) should equal the league-wide peer table's
   own season `toi_seconds` for him, the same "two different ways of
   counting the same underlying games must agree" logic
   `check_player_games_reconciliation` already applies to games played,
   just applied to seconds instead. Unlike that check, this one is NOT
   purely fail-closed -- real seconds-level data can legitimately be off
   by a rounding second or two (every underlying value here is already
   an exact integer-second sum with no floating-point rounding step, but
   a shift that straddles a period boundary could plausibly be
   attributed to the wrong side of it by a second):
   - **`TOI_RECONCILIATION_TOLERANCE_SECONDS` (2 seconds):** at or below
     this, no warning at all -- indistinguishable from exact.
   - Above that tolerance but below the hard threshold below: a loud
     warning (returned as a string list for the caller to print, run
     continues) -- worth a human's attention, not proof of a real bug.
   - **Hard threshold:** `max(TOI_RECONCILIATION_HARD_FLOOR_SECONDS
     (60), TOI_RECONCILIATION_HARD_FRACTION (0.15) * season toi)` --
     raises `CompletenessError`. The fraction catches a real error
     proportionally for a low-TOI player (where a flat 60s floor alone
     would be too lenient); the flat floor keeps a low-TOI player from
     hard-failing over a handful of genuinely tiny seconds.
   A player with ANY game missing TOI (shifts unavailable for that one
   game) is skipped by this check entirely for the same reason games
   with no TOI are skipped by check #3 -- his own-team sum would be a
   known UNDERCOUNT, not a real mismatch, and reporting that as a
   warning or failure would be misleading noise on top of an already-
   reported gap. A multi-team-season player is checked for the same
   "can never exceed" direction `check_player_games_reconciliation`
   already uses for games played (his own-team seconds are necessarily
   a part, not the whole, of his season total) -- exceeding it is
   impossible and hard-fails; being less than it is expected and never
   warned about.

5. **Team-record completeness** (`check_team_record_completeness`,
   team-data task, 2026-12-30): two fail-closed checks on the just-built
   team_record.json document. (a) The standings table's row count must
   equal `config/leagues.json`'s own `league_team_count` for that league
   (32 NHL, 12 PWHL at this writing) -- a parsing bug or a partial fetch
   that silently drops teams would otherwise publish a standings table
   that LOOKS complete but isn't. (b) This team's own `games_played` (as
   read off its standings row) must equal the number of game files
   already on disk under `data/<league>/<team>/games/` -- the same
   "two different ways of counting the same underlying games must
   agree" logic `check_player_games_reconciliation` already applies,
   just at the team level -- widened (PWHL points-rule fix, 2026-12-30)
   to also accept a game the document's own `excluded_games` list
   reports as deliberately excluded (a flagged exclusion, not a silent
   drop -- see that check's own docstring), and to print one soft
   warning per such game. Does NOT reconcile wins/losses/points against
   our own game files (this pipeline's own per-game documents don't
   store the final score at the team level -- only player-level stat
   lines -- so there is nothing to cross-check there without a new,
   unrequested field).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from wingdex_pipeline.io_paths import games_dir
from wingdex_pipeline.league_config import league_team_count


class CompletenessError(Exception):
    """Raised when either cross-check below finds a mismatch. Always
    fail-closed: the caller is expected to let this propagate and abort
    the run rather than catch and continue, same as a schema validation
    failure elsewhere in the pipeline.
    """


def check_schedule_completeness(expected_ids: set[int], *, league: str, team: str) -> None:
    """Raise CompletenessError unless the on-disk games/ directory for
    `team` holds exactly one file per finished, regular-season game id
    in `expected_ids` -- no fewer (a missing game), no more (an orphaned
    file from a stale team code or a game that's since been
    reclassified).

    `expected_ids` is computed by the CALLER (`ingest.ingest_team_games`
    for NHL via `sources.nhl.list_finished_games`;
    `ingest.ingest_pwhl_team_games` for PWHL via
    `sources.pwhl.list_finished_game_ids`) -- this function deliberately
    doesn't know which league's schedule shape produced the set, only
    that it reuses the SAME "what counts as finished" definition the
    ingestion loop itself just used to decide what to fetch (the point
    is catching a write-time gap, not re-litigating what "finished"
    means for either league).
    """
    directory = games_dir(league, team)
    on_disk_ids: set[int] = set()
    if directory.exists():
        for path in directory.glob("*.json"):
            try:
                on_disk_ids.add(int(path.stem))
            except ValueError:
                continue  # not a game file; not this check's concern

    missing = sorted(expected_ids - on_disk_ids)
    extra = sorted(on_disk_ids - expected_ids)
    if not missing and not extra:
        return

    parts = [
        f"schedule completeness check failed for {league}/{team}: "
        f"the schedule reports {len(expected_ids)} finished regular-season "
        f"game(s), but {len(on_disk_ids)} file(s) exist on disk."
    ]
    if missing:
        parts.append(f"Missing (in schedule, not on disk): {missing}.")
    if extra:
        parts.append(f"Extra (on disk, not in schedule): {extra}.")
    parts.append(
        "This is a fail-closed invariant, not a transient warning -- see "
        "pipeline/wingdex_pipeline/completeness.py. Re-run `wingdex-pipeline "
        "run` once the cause is understood; do not hand-edit data/ to make "
        "this pass."
    )
    raise CompletenessError(" ".join(parts))


@dataclass(frozen=True)
class FlaggedAppearance:
    """One (player, game) where `check_player_games_reconciliation` counted
    an "appearance with unknown TOI" rather than a measured one -- see that
    function's docstring and the module docstring's item 2. Always a
    skater, in practice (goalies and NHL skaters can never hit this path --
    see below) -- `role` is still carried for an honest, self-describing
    record rather than assuming the reader already knows that.
    """

    role: str
    player_id: int
    name: str
    game_id: int


def _own_games_played(
    rows: list[dict[str, Any]], *, require_toi: bool, allow_unknown_toi_as_played: bool
) -> tuple[int, list[int]]:
    """(how many of this player's own per-game rows actually show him
    playing, which of those games counted via the "appearance with
    unknown TOI" exception rather than a measured toi_seconds>0).

    `require_toi=True` (NHL skaters, and every league's goalies -- see
    `check_player_games_reconciliation`): a row counts if `toi_seconds`
    is a positive number (the common, measured case). A row with
    `toi_seconds` exactly `0` (a shift-feed entry that was found but
    summed to zero) never counts as played, full stop, regardless of
    `allow_unknown_toi_as_played` -- that flag only ever widens what
    happens for an EXPLICITLY NULL `toi_seconds`, never for a zero.

    `allow_unknown_toi_as_played=True` (skaters ONLY -- see
    `check_player_games_reconciliation`, which never passes this for
    goalies): a row with `toi_seconds is None` also counts as played --
    the module docstring item 2 PWHL-skater exception ("appearance with
    unknown TOI": she's in our own per-game file at all only because the
    league's own lineup feed listed her, independent of whether the
    separate shift feed has a usable row for her that game). With this
    flag `False` (goalies, always), a `toi_seconds is None` row does NOT
    count as played -- in practice this never actually matters for a
    goalie, since both leagues' ingest-time parsers drop a goalie row
    with falsy TOI before it ever reaches disk (sources/nhl.py/
    sources/pwhl.py), so a goalie row's `toi_seconds` is never `None` to
    begin with -- but the flag is still an explicit, role-scoped belt on
    top of that data-shape belt, not a reliance on the data shape alone.

    `require_toi=False` (Phase B: PWHL skaters, before `gameshifts`
    existed, which had no per-game TOI field at all -- see
    docs/DATA-SOURCES.md section 2): every row counts, full stop. Kept
    for any caller that still passes it; current production code always
    passes `True` for every role as of `skater_game_level_toi`.
    """
    if not require_toi:
        return len(rows), []
    played = 0
    unknown_toi_game_ids: list[int] = []
    for row in rows:
        has_toi_field = "toi_seconds" in row
        toi = row.get("toi_seconds")
        if toi is not None and toi > 0:
            played += 1
        elif allow_unknown_toi_as_played and has_toi_field and toi is None:
            # Explicitly null (not merely absent/malformed) -- the
            # "appearance with unknown TOI" exception, see this
            # function's docstring. Skaters only.
            played += 1
            unknown_toi_game_ids.append(row.get("game_id"))
    return played, unknown_toi_game_ids


def check_player_games_reconciliation(
    *,
    skater_rows_by_player: dict[int, list[dict[str, Any]]],
    goalie_rows_by_player: dict[int, list[dict[str, Any]]],
    skater_peers_by_id: dict[int, dict[str, Any]],
    goalie_peers_by_id: dict[int, dict[str, Any]],
    skater_requires_toi: bool = True,
) -> list[FlaggedAppearance]:
    """Raise CompletenessError listing every player whose own-team games
    played (from our per-game files) doesn't reconcile with the league
    peer table's season `games_played` for him, excluding the two
    documented exceptions: a multi-team season, and a PWHL skater's
    "appearance with unknown TOI" (both -- see module docstring item 2).

    Returns the list of every (player, game) counted via the latter
    exception -- empty in the common case -- so a caller can surface it
    to logs/the player document/the refresh status file rather than it
    passing by silently. This is a REPORTING return value only; it never
    changes whether this function raises.

    A player missing from the peer table entirely is a different,
    already-fail-closed problem (`compute_and_write_player_metrics`
    raises `ValueError` for that before this check would even run for
    him in practice) -- this function silently skips a missing peer row
    rather than duplicating that error, so the two failure messages never
    compete to explain the same root cause.

    `skater_requires_toi` (Phase B, default True): False for a league
    whose skater rows have no per-game TOI at all (no current league --
    PWHL's `skater_game_level_toi` has been True since Phase C). Goalies
    ALWAYS use `require_toi=True` regardless of league -- a dressed
    backup goalie who never left the bench is a real, confirmed pattern
    in BOTH leagues' feeds (see sources/nhl.py and sources/pwhl.py) --
    but see `_own_games_played`'s docstring for why this can never
    actually admit a goalie into the "unknown TOI" exception: a goalie
    row with falsy TOI is filtered out before it reaches disk, so
    `toi_seconds is None` is unreachable for that role.
    """
    mismatches: list[str] = []
    flagged: list[FlaggedAppearance] = []

    for role, rows_by_player, peers_by_id, require_toi in (
        ("skater", skater_rows_by_player, skater_peers_by_id, skater_requires_toi),
        ("goalie", goalie_rows_by_player, goalie_peers_by_id, True),
    ):
        for player_id, rows in rows_by_player.items():
            peer = peers_by_id.get(player_id)
            if peer is None:
                continue
            own_games, unknown_toi_game_ids = _own_games_played(
                rows, require_toi=require_toi, allow_unknown_toi_as_played=(role == "skater")
            )
            season_games = peer["games_played"]
            multi_team_season = "," in peer["team"]

            if multi_team_season:
                # Documented exception: season_games spans every team he
                # played for, of which this team's own files are only a
                # part -- own_games must still never exceed it, that
                # would mean double-counting a game, not a trade.
                if own_games > season_games:
                    mismatches.append(
                        f"{role} {peer['name']} (id={player_id}, multi-team season, "
                        f"team={peer['team']!r}): {own_games} own-team game(s) played "
                        f"exceeds his league-wide season total of {season_games} -- "
                        "impossible even accounting for a trade."
                    )
                continue

            if own_games != season_games:
                mismatches.append(
                    f"{role} {peer['name']} (id={player_id}, team={peer['team']!r}): "
                    f"{own_games} own-team game(s) played vs. {season_games} in the "
                    "league peer table -- no multi-team exception applies."
                )
                continue

            for game_id in unknown_toi_game_ids:
                flagged.append(
                    FlaggedAppearance(role=role, player_id=player_id, name=peer["name"], game_id=game_id)
                )

    if mismatches:
        message = (
            "player games-played reconciliation failed for "
            f"{len(mismatches)} player(s):\n  - "
            + "\n  - ".join(mismatches)
            + "\nThis is a fail-closed invariant, not a transient warning -- see "
            "pipeline/wingdex_pipeline/completeness.py. A real cause is usually "
            "either a missing ingested game (see check_schedule_completeness) or "
            "a peer table that needs refreshing; do not hand-edit data/ to make "
            "this pass."
        )
        raise CompletenessError(message)

    return flagged


# Phase C (PWHL gameshifts) -- see module docstring items 3/4 for the
# full reasoning behind every threshold below.
GAME_TOI_WARN_LOW_MULTIPLIER = 3.5
GAME_TOI_WARN_HIGH_MULTIPLIER = 6.5
GAME_TOI_HARD_LOW_MULTIPLIER = 2.0
GAME_TOI_HARD_HIGH_MULTIPLIER = 9.0

TOI_RECONCILIATION_TOLERANCE_SECONDS = 2
TOI_RECONCILIATION_HARD_FLOOR_SECONDS = 60
TOI_RECONCILIATION_HARD_FRACTION = 0.15


def check_game_toi_plausibility(game_docs: list[dict[str, Any]], *, league: str) -> list[str]:
    """See module docstring item 3. Returns the list of soft-warning
    strings (empty if none); raises `CompletenessError` immediately if
    ANY game is outside the hard band (collecting every hard failure
    into one message, same "report them all, not just the first" style
    as `check_player_games_reconciliation`). `league` is accepted only
    for the warning/error text (which league's game this is) -- the
    check itself is the same arithmetic regardless of league.
    """
    warnings: list[str] = []
    hard_failures: list[str] = []

    for doc in game_docs:
        if not doc.get("skater_toi_available"):
            continue  # nothing plausible or implausible to say -- see module docstring

        total_skater_toi = sum((s.get("toi_seconds") or 0) for s in doc.get("skaters", []))
        game_length_proxy = sum((g.get("toi_seconds") or 0) for g in doc.get("goalies", []))
        if game_length_proxy <= 0:
            # No usable game-length proxy (e.g. a game with no goalie
            # TOI recorded at all) -- can't form a band, skip rather
            # than divide by zero or fabricate a verdict.
            continue

        ratio = total_skater_toi / game_length_proxy
        context = (
            f"{league} game {doc.get('game_id')} ({doc.get('team')} vs. "
            f"{doc.get('opponent')}, {doc.get('game_date')}): total skater TOI "
            f"{total_skater_toi}s is {ratio:.2f}x the {game_length_proxy}s goalie-TOI "
            "game-length proxy"
        )
        if ratio < GAME_TOI_HARD_LOW_MULTIPLIER or ratio > GAME_TOI_HARD_HIGH_MULTIPLIER:
            hard_failures.append(
                f"{context} -- outside the "
                f"{GAME_TOI_HARD_LOW_MULTIPLIER}x-{GAME_TOI_HARD_HIGH_MULTIPLIER}x hard band."
            )
        elif ratio < GAME_TOI_WARN_LOW_MULTIPLIER or ratio > GAME_TOI_WARN_HIGH_MULTIPLIER:
            warnings.append(
                f"{context} -- outside the usual "
                f"{GAME_TOI_WARN_LOW_MULTIPLIER}x-{GAME_TOI_WARN_HIGH_MULTIPLIER}x band "
                "(unusual, not necessarily wrong -- see completeness.py)."
            )

    if hard_failures:
        raise CompletenessError(
            f"game TOI plausibility check failed for {len(hard_failures)} game(s):\n  - "
            + "\n  - ".join(hard_failures)
            + "\nThis is a fail-closed invariant -- see "
            "pipeline/wingdex_pipeline/completeness.py item 3. A real cause is usually a "
            "parsing bug (wrong units, a dropped side), not a benign on-ice-strength quirk."
        )

    for warning in warnings:
        print(f"[wingdex-pipeline] WARNING: {warning}")

    return warnings


def check_toi_reconciliation(
    *,
    skater_rows_by_player: dict[int, list[dict[str, Any]]],
    skater_peers_by_id: dict[int, dict[str, Any]],
    goalie_rows_by_player: dict[int, list[dict[str, Any]]],
    goalie_peers_by_id: dict[int, dict[str, Any]],
    skater_toi_tracked: bool = True,
) -> list[str]:
    """See module docstring item 4. Returns the list of soft-warning
    strings (empty if none); raises `CompletenessError` for any hard
    mismatch (collecting every one, same style as
    `check_player_games_reconciliation`).

    `skater_toi_tracked` (default True): False for a league/run where
    skater TOI isn't tracked at all (not currently any -- PWHL's
    `skater_game_level_toi` capability is True as of Phase C -- but kept
    as an explicit opt-out, same defensive shape
    `check_player_games_reconciliation`'s `skater_requires_toi` already
    has, rather than assuming every future league has game-level skater
    TOI). Goalies are ALWAYS checked regardless of this flag -- both
    leagues already have real per-game goalie TOI.
    """
    warnings: list[str] = []
    hard_failures: list[str] = []

    roles: list[tuple[str, dict[int, list[dict[str, Any]]], dict[int, dict[str, Any]]]] = []
    if skater_toi_tracked:
        roles.append(("skater", skater_rows_by_player, skater_peers_by_id))
    roles.append(("goalie", goalie_rows_by_player, goalie_peers_by_id))

    for role, rows_by_player, peers_by_id in roles:
        for player_id, rows in rows_by_player.items():
            peer = peers_by_id.get(player_id)
            if peer is None:
                continue  # a different, already-fail-closed problem elsewhere

            toi_values = [row.get("toi_seconds") for row in rows]
            if any(v is None for v in toi_values):
                # At least one of his own games has no TOI available at
                # all -- the sum would be a known undercount, not a
                # real mismatch. Skip silently; see module docstring.
                continue
            own_sum = sum(toi_values)
            season_toi = peer.get("toi_seconds")
            if season_toi is None:
                continue  # peer row itself has no season TOI to compare against
            multi_team_season = "," in peer["team"]

            if multi_team_season:
                if own_sum > season_toi:
                    hard_failures.append(
                        f"{role} {peer['name']} (id={player_id}, multi-team season, "
                        f"team={peer['team']!r}): {own_sum}s own-team TOI exceeds his "
                        f"league-wide season total of {season_toi}s -- impossible even "
                        "accounting for a trade."
                    )
                continue

            diff = abs(own_sum - season_toi)
            if diff <= TOI_RECONCILIATION_TOLERANCE_SECONDS:
                continue

            hard_threshold = max(
                TOI_RECONCILIATION_HARD_FLOOR_SECONDS,
                TOI_RECONCILIATION_HARD_FRACTION * season_toi,
            )
            message = (
                f"{role} {peer['name']} (id={player_id}, team={peer['team']!r}): "
                f"{own_sum}s own-team TOI vs. {season_toi}s in the league peer "
                f"table (diff {diff}s)"
            )
            if diff > hard_threshold:
                hard_failures.append(f"{message} -- exceeds the hard threshold of {hard_threshold:.0f}s.")
            else:
                warnings.append(f"{message} -- within tolerance of a real cause, not yet alarming.")

    if hard_failures:
        raise CompletenessError(
            f"TOI reconciliation failed for {len(hard_failures)} player(s):\n  - "
            + "\n  - ".join(hard_failures)
            + "\nThis is a fail-closed invariant -- see "
            "pipeline/wingdex_pipeline/completeness.py item 4. A real cause is usually a "
            "missing/duplicated shift, a stale peer table, or a game double-counted."
        )

    for warning in warnings:
        print(f"[wingdex-pipeline] WARNING: {warning}")

    return warnings


def check_team_record_completeness(document: dict, *, league: str, team: str) -> list[str]:
    """Raise CompletenessError if the just-built team_record.json
    document's FULL-LEAGUE standings universe is short a team, or if
    this team's own games-played (per its standings row) doesn't match
    the number of game files actually on disk -- see module docstring
    item 5. Returns the list of soft-warning strings (empty if none,
    printed the same way `check_game_toi_plausibility`'s are) for any
    of this team's own games the document's `excluded_games` list
    reports (PWHL points-rule fix, 2026-12-30 -- `sources/pwhl.py`'s
    `parse_pwhl_standings` excludes, rather than guesses at, a game
    whose finish type it couldn't determine). A non-empty
    `excluded_games` list is never itself fail-closed -- it only widens
    the games-played reconciliation below by exactly that many games, so
    a DELIBERATELY excluded-and-flagged game doesn't trip the same
    check that exists to catch a SILENTLY dropped one; always empty for
    NHL, whose standings come from the league's own already-computed
    cumulative totals.

    Reads `team_record.rank.league.of` for the team-count check, NOT
    `len(standings_table.rows)` -- `standings_table` is deliberately
    narrower than the full league for NHL (scoped to this team's own
    division, by the site layout's own design: see
    data/schema/team_record.schema.json's `scope` field), while
    `rank.league.of` is always computed from the full, un-narrowed
    standings response in both sources/nhl.py's `parse_nhl_standings`
    and sources/pwhl.py's `parse_pwhl_standings` -- the right field to
    assert "we really did see every team" against.
    """
    expected_teams = league_team_count(league)
    actual_teams = document["team_record"]["rank"]["league"]["of"]
    if actual_teams != expected_teams:
        raise CompletenessError(
            f"team-record completeness check failed for {league}/{team}: expected "
            f"{expected_teams} teams in the full league standings (config/leagues.json's "
            f"league_team_count), found {actual_teams}. This is a fail-closed "
            "invariant -- see pipeline/wingdex_pipeline/completeness.py item 5."
        )

    excluded_for_team = [g for g in document.get("excluded_games", []) if team in (g["home"], g["away"])]
    warnings = [
        f"{league}/{team}: game {g['game_id']} ({g['home']} vs. {g['away']}, {g['date']}) excluded "
        f"from standings -- {g['reason']}"
        for g in excluded_for_team
    ]
    for warning in warnings:
        print(f"[wingdex-pipeline] WARNING: {warning}")

    directory = games_dir(league, team)
    on_disk_count = len(list(directory.glob("*.json"))) if directory.exists() else 0
    reported_gp = document["team_record"]["games_played"]
    expected_on_disk = reported_gp + len(excluded_for_team)
    if on_disk_count != expected_on_disk:
        raise CompletenessError(
            f"team-record completeness check failed for {league}/{team}: the "
            f"standings row reports {reported_gp} games played ({len(excluded_for_team)} "
            f"excluded game(s) on top of that), so {expected_on_disk} game file(s) were "
            f"expected on disk, but {on_disk_count} exist under data/{league}/{team}/games/. "
            "This is a fail-closed invariant -- see pipeline/wingdex_pipeline/completeness.py "
            "item 5. Re-run `wingdex-pipeline run` once the cause is understood; do "
            "not hand-edit data/ to make this pass."
        )
    return warnings
