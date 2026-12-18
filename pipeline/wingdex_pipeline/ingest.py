"""Orchestrates per-game ingestion: find finished games for a team that we
haven't already written a derived file for, fetch + parse + validate +
write each one.

Idempotency: a game is skipped if data/<league>/<team>/games/<id>.json
already exists. Re-running the pipeline the same night (or any night) is
safe and cheap -- it only fetches games it hasn't seen before. If a
finished game's boxscore needs correcting after the fact (rare, but the
NHL does sometimes amend a boxscore), delete that one file and re-run.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from wingdex_pipeline.completeness import check_schedule_completeness
from wingdex_pipeline.io_paths import game_file_path
from wingdex_pipeline.peers import now_iso
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.sources.nhl import NHLSource, list_finished_games, parse_boxscore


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
    check_schedule_completeness(schedule, league=league, team=team)

    return IngestResult(season=season, written_game_ids=written, skipped_game_ids=skipped)
