"""One-command pipeline entry point.

    uv run wingdex-pipeline run --source fixtures   # offline, no network
    uv run wingdex-pipeline run --source live        # hits the real NHL API
    uv run wingdex-pipeline inspect list              # read-only local data exploration
    uv run wingdex-pipeline inspect player "Dach"
    uv run wingdex-pipeline inspect compare "Dach" "Larkin"

See README.md "Running the pipeline" and "Exploring the data locally"
for the full setup.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from wingdex_pipeline import inspect as inspect_module
from wingdex_pipeline.http import RateLimitedSession
from wingdex_pipeline.ingest import ingest_team_games
from wingdex_pipeline.league_config import publish_league_capabilities
from wingdex_pipeline.metrics.player_metrics import compute_and_write_player_metrics
from wingdex_pipeline.peers import refresh_league_peers
from wingdex_pipeline.sources.nhl import NHLFixtureSource, NHLLiveSource, NHLSource

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "nhl"


def build_source(source_name: str) -> NHLSource:
    if source_name == "live":
        return NHLLiveSource(RateLimitedSession())
    if source_name == "fixtures":
        return NHLFixtureSource(FIXTURE_DIR)
    raise ValueError(f"Unknown source {source_name!r}")


def run(*, team: str, source_name: str) -> int:
    source = build_source(source_name)

    print("[wingdex-pipeline] validating + publishing league capabilities config...")
    publish_league_capabilities()

    print(f"[wingdex-pipeline] ingesting finished {team} games (source={source_name})...")
    ingest_result = ingest_team_games(source, team=team)
    print(
        f"  season {ingest_result.season}: wrote {len(ingest_result.written_game_ids)} "
        f"new game(s), skipped {len(ingest_result.skipped_game_ids)} already-ingested game(s)"
    )
    if ingest_result.written_game_ids:
        print(f"  new game ids: {ingest_result.written_game_ids}")

    print("[wingdex-pipeline] refreshing league-wide peer tables...")
    peers_result = refresh_league_peers(source, season=ingest_result.season)
    print(
        f"  season {peers_result.season}: {peers_result.skater_count} skaters, "
        f"{peers_result.goalie_count} goalies"
    )

    print("[wingdex-pipeline] computing per-player metrics (+ fetching any new career baselines)...")
    metrics_result = compute_and_write_player_metrics(
        source=source, team=team, season=ingest_result.season
    )
    print(
        f"  season {metrics_result.season}: wrote {metrics_result.skater_count} skater "
        f"page(s), {metrics_result.goalie_count} goalie page(s)"
    )

    print("[wingdex-pipeline] done.")
    return 0


def _slim_list_row(player: dict) -> dict:
    """The subset of a player doc `inspect list` shows -- not the whole
    document (that's what `inspect player` is for)."""
    return {
        "player_id": player["player_id"],
        "name": player["name"],
        "position": player["position"],
        "team": player["team"],
        "games_played_with_team": player["games_played_with_team"],
        "meets_min_sample": player["meets_min_sample"],
    }


def inspect_list(*, league: str, as_json: bool) -> int:
    players = inspect_module.load_all_players(league)
    if not players:
        print(f"No player data found for league {league!r}. Run `wingdex-pipeline run` first.")
        return 0
    if as_json:
        print(json.dumps([_slim_list_row(p) for p in players], indent=2))
    else:
        print(inspect_module.format_list_table(players))
    return 0


def inspect_player(query: str, *, league: str, as_json: bool) -> int:
    players = inspect_module.load_all_players(league)
    try:
        player = inspect_module.find_player(query, players)
    except (inspect_module.PlayerNotFoundError, inspect_module.AmbiguousPlayerQueryError) as exc:
        print(f"[wingdex-pipeline] {exc}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(player, indent=2))
    else:
        print(inspect_module.format_player_detail(player))
    return 0


def inspect_compare(query_a: str, query_b: str, *, league: str, as_json: bool) -> int:
    players = inspect_module.load_all_players(league)
    try:
        player_a = inspect_module.find_player(query_a, players)
        player_b = inspect_module.find_player(query_b, players)
    except (inspect_module.PlayerNotFoundError, inspect_module.AmbiguousPlayerQueryError) as exc:
        print(f"[wingdex-pipeline] {exc}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps({"a": player_a, "b": player_b}, indent=2))
        return 0
    try:
        print(inspect_module.format_compare_table(player_a, player_b))
    except ValueError as exc:
        print(f"[wingdex-pipeline] {exc}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="wingdex-pipeline",
        description=(
            "Fetch finished games for one team plus league-wide peer stats, "
            "write validated derived data for the site to read, and inspect "
            "that data locally."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser(
        "run", help="fetch games + peers and compute per-player metrics"
    )
    run_parser.add_argument(
        "--source",
        choices=["fixtures", "live"],
        default="fixtures",
        help="fixtures = offline, committed test data (default); live = real NHL API",
    )
    run_parser.add_argument("--team", default="DET", help="team abbreviation (default: DET)")

    inspect_parser = subparsers.add_parser(
        "inspect",
        help="read-only local exploration of already-generated data/ (no network, no writes)",
    )
    inspect_subparsers = inspect_parser.add_subparsers(dest="inspect_command", required=True)

    list_parser = inspect_subparsers.add_parser(
        "list", help="list every player with position, GP, and sample-size flag"
    )
    list_parser.add_argument("--league", default="nhl")
    list_parser.add_argument("--json", action="store_true", dest="as_json")

    player_parser = inspect_subparsers.add_parser(
        "player", help="one player's season stats, percentiles, and trend"
    )
    player_parser.add_argument("query", help="player name (partial match ok) or numeric player_id")
    player_parser.add_argument("--league", default="nhl")
    player_parser.add_argument("--json", action="store_true", dest="as_json")

    compare_parser = inspect_subparsers.add_parser(
        "compare", help="side-by-side comparison of two same-position players"
    )
    compare_parser.add_argument("query_a", help="first player: name (partial match ok) or player_id")
    compare_parser.add_argument("query_b", help="second player: name (partial match ok) or player_id")
    compare_parser.add_argument("--league", default="nhl")
    compare_parser.add_argument("--json", action="store_true", dest="as_json")

    args = parser.parse_args(argv)

    if args.command == "run":
        return run(team=args.team, source_name=args.source)

    if args.command == "inspect":
        if args.inspect_command == "list":
            return inspect_list(league=args.league, as_json=args.as_json)
        if args.inspect_command == "player":
            return inspect_player(args.query, league=args.league, as_json=args.as_json)
        if args.inspect_command == "compare":
            return inspect_compare(
                args.query_a, args.query_b, league=args.league, as_json=args.as_json
            )
        parser.error(f"Unknown inspect subcommand {args.inspect_command!r}")  # pragma: no cover

    parser.error(f"Unknown command {args.command!r}")  # pragma: no cover
    return 1  # pragma: no cover - argparse.error exits before this


if __name__ == "__main__":
    sys.exit(main())
