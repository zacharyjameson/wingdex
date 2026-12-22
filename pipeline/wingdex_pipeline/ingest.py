"""Orchestrates per-game ingestion: find finished games for a team that we
haven't already written a derived file for, fetch + parse + validate +
write each one.

Idempotency: a game is skipped if data/<league>/<team>/games/<id>.json
already exists. Re-running the pipeline the same night (or any night) is
safe and cheap -- it only fetches games it hasn't seen before. If a
finished game's boxscore needs correcting after the fact (rare, but the
NHL does sometimes amend a boxscore), delete that one file and re-run.

**PWHL skater TOI (Phase C) is a SEPARATE enrichment pass, not part of
the fetch-and-write loop above.** `gamesummary` (the box-score-equivalent
view the loop above fetches) has no per-game skater ice time at all --
that lives on a different view, `gameshifts` (docs/DATA-SOURCES.md
2.11.1). `enrich_pwhl_games_with_shifts` below runs after every finished
game already has a base document on disk (whether written just now or
in an earlier run) and merges in that second fetch. Same one-fetch-per-
finished-game idempotency contract as the base loop, but keyed on its
own signal: a game document already carrying a `skater_toi_available`
key (True OR False) is considered "already attempted" and is never
refetched automatically -- exactly one gameshifts call per finished
game, success or failure, same as `gamesummary` gets exactly one
regardless of outcome. If shifts come back wrong for a game, the
documented fix is the same one the module docstring above already
gives for a bad gamesummary: delete that game's file and re-run.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

import requests

from wingdex_pipeline.completeness import check_game_toi_plausibility, check_schedule_completeness
from wingdex_pipeline.io_paths import game_file_path, shots_file_path
from wingdex_pipeline.league_config import shot_zones_config
from wingdex_pipeline.models import GameShotsDocument
from wingdex_pipeline.peers import now_iso
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.sources.nhl import (
    NHLSource,
    list_finished_games,
    parse_boxscore,
    parse_play_by_play_shots,
)
from wingdex_pipeline.sources.pwhl import (
    PWHLSource,
    list_finished_game_ids,
    merge_shifts_into_game_document,
    parse_game_shifts,
    parse_game_summary,
    resolve_team_id,
    team_code_by_id,
)
from wingdex_pipeline.sources.pwhl import latest_regular_season as pwhl_latest_regular_season


@dataclass(frozen=True)
class IngestResult:
    season: str
    written_game_ids: list[int]
    skipped_game_ids: list[int]


def determine_season(schedule: dict) -> str:
    """The season id as a string, e.g. "20262027".

    Read from the schedule response's own `currentSeason` field rather
    than derived from today's date -- during Phase 0 probing, hand-deriving
    this from the calendar was the first bug we hit (queried last season's
    *completed* stats by mistake). The schedule endpoint already knows
    which season is current; trust it instead of recomputing.
    """
    return str(schedule["currentSeason"])


def ingest_team_games(
    source: NHLSource, *, team: str, league: str = "nhl"
) -> IngestResult:
    schedule = source.get_team_schedule_season(team)
    season = determine_season(schedule)
    finished_games = list_finished_games(schedule, team)

    written: list[int] = []
    skipped: list[int] = []

    for game in finished_games:
        game_id = game["id"]
        path = game_file_path(league, team, game_id)
        if path.exists():
            skipped.append(game_id)
            continue

        fetched = source.get_boxscore(game_id)
        document = parse_boxscore(
            fetched, season=season, team=team, fetched_at=now_iso()
        )
        document_dict = document.to_dict()
        validate_document(document_dict, "game_player_stats.schema.json")

        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(document_dict, f, indent=2)
            f.write("\n")
        written.append(game_id)

    # Fail-closed completeness check (owner-approved 2026-12-18, added
    # before the first real --source live run): every finished,
    # regular-season game the schedule just reported must now have a file
    # on disk, no more and no fewer -- see completeness.py's module
    # docstring. Deliberately runs AFTER the loop above, once every write
    # this call was going to make has actually happened.
    expected_ids = {g["id"] for g in finished_games}
    check_schedule_completeness(expected_ids, league=league, team=team)

    return IngestResult(season=season, written_game_ids=written, skipped_game_ids=skipped)


@dataclass(frozen=True)
class ShotsIngestResult:
    written_game_ids: list[int]
    skipped_game_ids: list[int]


def ingest_team_shots(source: NHLSource, *, team: str, league: str = "nhl") -> ShotsIngestResult:
    """One extra play-by-play call per finished game not already written
    to `data/<league>/<team>/shots/<id>.json` -- mirrors
    `ingest_team_games`'s idempotency contract (skip if the file already
    exists), but as its own standalone fetch-parse-write loop rather than
    an enrichment of the games/ document, since not every schema-version
    bump that touches shots needs to touch the (larger, more central)
    game-stats document and vice versa (see models.GameShotsDocument).

    Deliberately does NOT depend on `ingest_team_games` having already
    written a games/ file for the same game -- this reads the same
    schedule/finished-games list independently, so it can be run on its
    own (e.g. backfilling shots for games whose base document already
    existed from an earlier run, before this feature existed).
    """
    schedule = source.get_team_schedule_season(team)
    finished_games = list_finished_games(schedule, team)
    zones_config = shot_zones_config(league)

    written: list[int] = []
    skipped: list[int] = []

    for game in finished_games:
        game_id = game["id"]
        path = shots_file_path(league, team, game_id)
        if path.exists():
            skipped.append(game_id)
            continue

        fetched = source.get_play_by_play(game_id)
        shots = parse_play_by_play_shots(fetched, team=team, zones_config=zones_config)
        document = GameShotsDocument(
            league=league,
            game_id=game_id,
            team=team,
            source_endpoint=fetched.source_endpoint,
            fetched_at=now_iso(),
            raw_response_hash=hashlib.sha256(fetched.raw_bytes).hexdigest(),
            shots=shots,
        )
        document_dict = document.to_dict()
        validate_document(document_dict, "shots.schema.json")

        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(document_dict, f, indent=2)
            f.write("\n")
        written.append(game_id)

    return ShotsIngestResult(written_game_ids=written, skipped_game_ids=skipped)


@dataclass(frozen=True)
class ShiftsEnrichmentResult:
    """Outcome of `enrich_pwhl_games_with_shifts` -- disjoint, every
    finished game id this run knew about lands in exactly one list.
    """

    fetched_game_ids: list[int]
    unavailable_game_ids: list[int]
    already_done_game_ids: list[int]


def enrich_pwhl_games_with_shifts(
    source: PWHLSource,
    *,
    league: str,
    team_code: str,
    game_ids: list[int],
    pending_documents: dict[int, dict] | None = None,
) -> ShiftsEnrichmentResult:
    """For every finished game id in `game_ids`, fetch+parse `gameshifts`
    and merge it in exactly once; mark the game `skater_toi_available=
    False` instead of raising if the fetch or parse fails for that one
    game. A `CircuitBreakerOpenError`/`CallBudgetExceededError` from
    `source.get_game_shifts` is NOT caught here -- those are pipeline-
    level stop conditions (the API is unreachable / the run's whole
    budget is gone), not a per-game data issue, and must abort the run
    the same way they would anywhere else this pipeline makes a live
    call.

    `pending_documents` (keyed by game_id): in-memory base documents the
    caller just built THIS run but has not written to disk yet -- every
    one of these is a brand-new game and therefore always gets a shifts
    attempt (there's no "already done" question for a document that
    doesn't exist on disk yet). This function performs the FIRST and
    ONLY write for these, merging shifts in before the base document
    ever hits disk -- deliberately not two separate writes (base, then
    enrich), which would otherwise make a freshly-ingested game
    indistinguishable on disk from one that's already had a shifts
    attempt (both would carry a `skater_toi_available` key immediately),
    defeating the "already attempted" signal below.

    Every OTHER id in `game_ids` (not in `pending_documents`) is read
    from disk: a document already carrying a `skater_toi_available` key
    is "already attempted" and skipped; one without it predates this
    Phase C feature and gets backfilled the same way.
    """
    pending_documents = pending_documents or {}
    fetched: list[int] = []
    unavailable: list[int] = []
    already_done: list[int] = []

    for game_id in game_ids:
        path = game_file_path(league, team_code, game_id)
        is_pending = game_id in pending_documents

        if is_pending:
            doc = pending_documents[game_id]
        else:
            if not path.exists():
                # Every non-pending id in game_ids already existed on
                # disk before this run -- this branch should be
                # unreachable, but a missing file is a different,
                # already-fail-closed problem
                # (check_schedule_completeness below), not this
                # function's concern.
                continue

            with path.open("r", encoding="utf-8") as f:
                doc = json.load(f)

            if "skater_toi_available" in doc:
                already_done.append(game_id)
                continue

        try:
            fetched_shifts = source.get_game_shifts(game_id)
            shift_totals = parse_game_shifts(fetched_shifts)
            merged = merge_shifts_into_game_document(
                doc,
                shift_totals,
                source_endpoint=fetched_shifts.source_endpoint,
                raw_response_hash=hashlib.sha256(fetched_shifts.raw_bytes).hexdigest(),
            )
            fetched.append(game_id)
        except (requests.RequestException, ValueError) as exc:
            print(
                f"[wingdex-pipeline] WARNING: gameshifts unavailable for PWHL game "
                f"{game_id} ({exc!r}) -- marking this game's skater TOI unavailable "
                "rather than guessing. This game will NOT be retried automatically "
                "(see ingest.py's module docstring); delete its file to force a refetch.",
            )
            merged = merge_shifts_into_game_document(
                doc, None, source_endpoint=None, raw_response_hash=None
            )
            unavailable.append(game_id)

        validate_document(merged, "game_player_stats.schema.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(merged, f, indent=2)
            f.write("\n")

    return ShiftsEnrichmentResult(
        fetched_game_ids=fetched,
        unavailable_game_ids=unavailable,
        already_done_game_ids=already_done,
    )


@dataclass(frozen=True)
class PWHLIngestResult:
    season_id: str
    team_id: str
    team_code: str
    written_game_ids: list[int]
    skipped_game_ids: list[int]
    shifts: ShiftsEnrichmentResult


def ingest_pwhl_team_games(
    source: PWHLSource,
    *,
    team_code: str,
    league: str = "pwhl",
    check_toi_plausibility: bool = True,
) -> PWHLIngestResult:
    """PWHL counterpart of `ingest_team_games` -- see sources/pwhl.py's
    module docstring for the endpoint shapes this is built from. Same
    idempotency contract: a game already on disk at
    data/<league>/<team>/games/<id>.json is never refetched for its
    gamesummary. Its gameshifts (skater TOI) fetch has the SAME
    idempotency contract but is a separate pass -- see
    `enrich_pwhl_games_with_shifts` and this module's own docstring.

    Costs 3 live calls before the first game fetch (seasons,
    teamsbyseason, schedule), then 1 per NEW finished game for
    gamesummary, plus 1 more per finished game whose shifts haven't been
    attempted yet (every finished game, the first time this runs against
    real data) -- independent of `peers.refresh_pwhl_league_peers`'s own
    2.

    `check_toi_plausibility` (default True): set False against fixtures
    (same `source_name == "live"` gating `wingdex_pipeline.cli.run_pwhl`
    already applies to `compute_and_write_player_metrics`'s own
    `check_completeness`). The committed PWHL fixtures deliberately
    trim a game's own `skaters` list to 3-4 real players for file size
    (see tests/fixtures/pwhl/README.md) -- real, but not a real team's
    full roster, so the ratio this check expects (full team skater TOI
    vs. the game's goalie-TOI proxy) is meaningless against it. This is
    NOT the same gate as `check_schedule_completeness` just below, which
    only compares game-id counts and stays meaningful (and on) for
    fixtures too.
    """
    seasons = source.get_seasons()
    season_row = pwhl_latest_regular_season(seasons)
    season_id = str(season_row["season_id"])

    teams = source.get_teams_by_season(season_id)
    team_id = resolve_team_id(teams, team_code)
    code_by_id = team_code_by_id(teams)

    schedule = source.get_schedule(team_id=team_id, season_id=season_id)
    finished_ids = list_finished_game_ids(schedule.rows)

    written: list[int] = []
    skipped: list[int] = []
    pending_documents: dict[int, dict] = {}
    for game_id in finished_ids:
        path = game_file_path(league, team_code, game_id)
        if path.exists():
            skipped.append(game_id)
            continue

        fetched = source.get_game_summary(game_id)
        document = parse_game_summary(
            fetched,
            season=season_id,
            team_id=team_id,
            team_code=team_code,
            team_code_by_id_map=code_by_id,
            fetched_at=now_iso(),
        )
        document_dict = document.to_dict()
        # Not written to disk yet -- deliberately deferred until after
        # the shifts enrichment pass below merges in real per-game TOI,
        # so a brand-new game gets exactly one write, not two (see
        # enrich_pwhl_games_with_shifts's own docstring on why two
        # writes would break its "already attempted" signal).
        pending_documents[game_id] = document_dict
        written.append(game_id)

    shifts_result = enrich_pwhl_games_with_shifts(
        source,
        league=league,
        team_code=team_code,
        game_ids=finished_ids,
        pending_documents=pending_documents,
    )

    check_schedule_completeness(set(finished_ids), league=league, team=team_code)

    # Plausibility check on the freshly-merged TOI (completeness.py's
    # module docstring has the thresholds and reasoning) -- runs over
    # every one of this team's own finished-game documents currently on
    # disk, not just the ones this run touched, since a prior run's
    # already-merged games are just as much "this run's published data"
    # as anything written just now. Skipped against fixtures -- see this
    # function's own docstring on `check_toi_plausibility`.
    if check_toi_plausibility:
        all_docs = []
        for game_id in finished_ids:
            path = game_file_path(league, team_code, game_id)
            if path.exists():
                with path.open("r", encoding="utf-8") as f:
                    all_docs.append(json.load(f))
        check_game_toi_plausibility(all_docs, league=league)

    return PWHLIngestResult(
        season_id=season_id,
        team_id=team_id,
        team_code=team_code,
        written_game_ids=written,
        skipped_game_ids=skipped,
        shifts=shifts_result,
    )
