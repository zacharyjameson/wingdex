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
   those files where he actually played (`toi_seconds > 0` -- a player
   dressed as a healthy scratch or a backup goalie who never entered the
   game should not count as "played") must equal the league-wide peer
   table's own `games_played` for him -- UNLESS his peer row's `team`
   field names more than one team this season (the existing
   `multi_team_season` signal, "MTL,DET" etc. -- see
   `metrics/player_metrics.py`'s module docstring on mid-season trades).
   That is the one documented exception: a traded player's season-wide
   `games_played` necessarily exceeds what we see in just this team's own
   boxscores, by construction, not by data loss. Every other player's two
   counts come from the exact same underlying NHL games, counted two
   different ways (our own ingested boxscores vs. the league's own
   aggregate) -- they must agree, or something is wrong (a missed game, a
   row that silently lost its TOI, a peer table that's stale relative to
   what we've actually ingested).
"""

from __future__ import annotations

from typing import Any

from wingdex_pipeline.io_paths import games_dir
from wingdex_pipeline.sources.nhl import list_finished_games


class CompletenessError(Exception):
    """Raised when either cross-check below finds a mismatch. Always
    fail-closed: the caller is expected to let this propagate and abort
    the run rather than catch and continue, same as a schema validation
    failure elsewhere in the pipeline.
    """


def check_schedule_completeness(
    schedule: dict[str, Any], *, league: str, team: str
) -> None:
    """Raise CompletenessError unless the on-disk games/ directory for
    `team` holds exactly one file per finished, regular-season game the
    schedule reports -- no fewer (a missing game), no more (an orphaned
    file from a stale team code or a game that's since been reclassified).
    """
    expected_ids = {g["id"] for g in list_finished_games(schedule, team)}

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


def _own_games_played(rows: list[dict[str, Any]]) -> int:
    """How many of this player's own per-game rows actually show him
    playing -- `toi_seconds > 0`, per the module docstring. A row with
    `toi_seconds` missing or zero (dressed but never appeared, or a data
    gap) does not count as a game played.
    """
    return sum(1 for row in rows if (row.get("toi_seconds") or 0) > 0)


def check_player_games_reconciliation(
    *,
    skater_rows_by_player: dict[int, list[dict[str, Any]]],
    goalie_rows_by_player: dict[int, list[dict[str, Any]]],
    skater_peers_by_id: dict[int, dict[str, Any]],
    goalie_peers_by_id: dict[int, dict[str, Any]],
) -> None:
    """Raise CompletenessError listing every player whose own-team games
    played (from our per-game files) doesn't reconcile with the league
    peer table's season `games_played` for him, excluding the one
    documented exception (a multi-team season -- see module docstring).

    A player missing from the peer table entirely is a different,
    already-fail-closed problem (`compute_and_write_player_metrics`
    raises `ValueError` for that before this check would even run for
    him in practice) -- this function silently skips a missing peer row
    rather than duplicating that error, so the two failure messages never
    compete to explain the same root cause.
    """
    mismatches: list[str] = []

    for role, rows_by_player, peers_by_id in (
        ("skater", skater_rows_by_player, skater_peers_by_id),
        ("goalie", goalie_rows_by_player, goalie_peers_by_id),
    ):
        for player_id, rows in rows_by_player.items():
            peer = peers_by_id.get(player_id)
            if peer is None:
                continue
            own_games = _own_games_played(rows)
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
                        f"team={peer['team']!r}): {own_games} own-team game(s) with "
                        f"toi_seconds>0 exceeds his league-wide season total of "
                        f"{season_games} -- impossible even accounting for a trade."
                    )
                continue

            if own_games != season_games:
                mismatches.append(
                    f"{role} {peer['name']} (id={player_id}, team={peer['team']!r}): "
                    f"{own_games} own-team game(s) with toi_seconds>0 vs. "
                    f"{season_games} in the league peer table -- no multi-team "
                    "exception applies."
                )

    if not mismatches:
        return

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
