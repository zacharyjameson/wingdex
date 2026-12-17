"""Read-only local inspection of pipeline-generated data, for the owner
to spot-check numbers against the eye test (and against NHL.com) without
standing up a server -- see the README's "Exploring the data locally"
section for the rationale (no HTTP API, no local web app; Phase 3's
Astro dev server is the eventual local frontend).

This module only *reads* `data/<league>/players/*.json` (the files
`metrics/player_metrics.py` already writes and validates) and formats
them as plain text. It never writes anything, never hits the network,
and knows nothing about argparse -- `cli.py` wires this up to the
`inspect` subcommands and handles printing/exit codes.
"""

from __future__ import annotations

import json
from typing import Any

from wingdex_pipeline.io_paths import players_dir

# Percentile -> plain-language tier, for `inspect player`'s human-readable
# output only -- this is a CLI convenience, not part of the pipeline's
# data contract (the schema only ever stores the numeric percentile).
# The boundaries are a judgment call (not derived from anything
# statistical), picked to read naturally; treat them as provisional,
# not a design decision for the eventual Phase 3 site.
PERCENTILE_TIERS: list[tuple[float, str]] = [
    (90.0, "elite"),
    (70.0, "above average"),
    (30.0, "average"),
    (10.0, "below average"),
]
BELOW_LOWEST_TIER_LABEL = "well below average"


def percentile_tier_label(percentile: float) -> str:
    for threshold, label in PERCENTILE_TIERS:
        if percentile >= threshold:
            return label
    return BELOW_LOWEST_TIER_LABEL


class PlayerNotFoundError(Exception):
    """No player doc matches the given query."""


class AmbiguousPlayerQueryError(Exception):
    """More than one player doc matches a name query, and none of them
    is an exact (case-insensitive) match that would break the tie."""

    def __init__(self, query: str, matches: list[dict[str, Any]]) -> None:
        self.query = query
        self.matches = matches
        shown = ", ".join(f"{m['name']} (id {m['player_id']})" for m in matches)
        super().__init__(
            f"{len(matches)} players match {query!r}: {shown}. "
            "Re-run with one of the numeric player_ids shown above to disambiguate."
        )


def load_all_players(league: str = "nhl") -> list[dict[str, Any]]:
    """Every player doc in data/<league>/players/, sorted by name. Empty
    list (not an error) if the directory doesn't exist yet -- that just
    means the pipeline hasn't been run for this league locally."""
    directory = players_dir(league)
    if not directory.exists():
        return []
    docs = []
    for path in sorted(directory.glob("*.json")):
        with path.open("r", encoding="utf-8") as f:
            docs.append(json.load(f))
    docs.sort(key=lambda d: d["name"])
    return docs


def find_player(query: str, players: list[dict[str, Any]]) -> dict[str, Any]:
    """Find one player doc by exact numeric player_id, or by
    case-insensitive substring match on name. Raises rather than
    guessing when the query is ambiguous or matches nothing -- a CLI
    tool for spot-checking data should never silently show the wrong
    player.
    """
    query = query.strip()
    if query.isdigit():
        wanted_id = int(query)
        for player in players:
            if player["player_id"] == wanted_id:
                return player
        raise PlayerNotFoundError(f"No player with id {wanted_id} in the loaded data.")

    needle = query.lower()
    matches = [p for p in players if needle in p["name"].lower()]
    if not matches:
        raise PlayerNotFoundError(f"No player name matches {query!r}.")
    if len(matches) == 1:
        return matches[0]

    exact = [p for p in matches if p["name"].lower() == needle]
    if len(exact) == 1:
        return exact[0]
    raise AmbiguousPlayerQueryError(query, matches)


def _render_table(headers: list[str], rows: list[list[str]]) -> str:
    """A minimal, dependency-free plain-text table: left-aligned
    columns, a header separator, nothing fancier. Good enough for a
    terminal spot-check; not trying to be a TUI.
    """
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    def format_row(cells: list[str]) -> str:
        return "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(cells))

    lines = [format_row(headers), "  ".join("-" * w for w in widths)]
    lines.extend(format_row(row) for row in rows)
    return "\n".join(lines)


def format_list_table(players: list[dict[str, Any]]) -> str:
    """One row per player: name, position, team, games played with this
    team, and whether they meet the min-sample threshold at all (the
    same `meets_min_sample` flag every stat's status is ultimately
    gated on -- see player_metrics.py).
    """
    headers = ["Player", "Pos", "Team", "GP (team)", "Sample"]
    rows = []
    for p in players:
        sample = "ok" if p["meets_min_sample"] else "limited"
        rows.append(
            [p["name"], p["position"], p["team"], str(p["games_played_with_team"]), sample]
        )
    return _render_table(headers, rows)


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _stat_value_cell(stat: dict[str, Any]) -> str:
    value = stat["season_value"]
    if value is None:
        return "--"
    return f"{value:g}"


def _stat_rank_cell(stat: dict[str, Any]) -> str:
    status = stat["status"]
    if status == "ranked":
        pct = stat["percentile"]
        return f"{_ordinal(round(pct))} pct ({percentile_tier_label(pct)})"
    if status == "limited_sample":
        return "limited sample -- not ranked"
    if status == "unranked":
        return "not ranked" + (f" ({stat['comparability']})" if stat.get("comparability") else "")
    return "no data"


def _trend_cell(stat: dict[str, Any]) -> str:
    trend = stat["trend"]
    if trend["status"] == "ok":
        return f"{trend['direction_label']} (last {trend['rolling_games_count']})"
    if trend["status"] in ("insufficient_games", "insufficient_power"):
        return trend["direction_label"] or "not enough games yet"
    if trend["status"] == "no_data":
        return "no data"
    return "n/a"  # not_applicable


def _career_cell(stat: dict[str, Any]) -> str:
    """The season-vs-career-baseline view (see metrics/career.py):
    where this season's own number sits relative to every prior
    completed season, never the one in progress.
    """
    career = stat["career"]
    status = career["status"]
    if status == "ok":
        return f"{career['direction_label']} (vs {career['prior_seasons_count']} prior seasons)"
    if status == "no_prior_seasons":
        return "no prior NHL seasons"
    if status == "not_enough_career_data":
        return "not enough career data yet"
    if status == "insufficient_power":
        label = career["direction_label"] or "too few events to compare to his career"
        reason = career.get("reason")
        if reason == "season_thin":
            return f"{label} (this season's own sample is too thin)"
        if reason == "career_thin":
            return f"{label} (career sample too thin for this stat)"
        if reason == "both":
            return f"{label} (both samples too thin)"
        return label
    if status == "no_data":
        return "no data"
    return "n/a"  # not_applicable


def format_player_detail(player: dict[str, Any]) -> str:
    lines = [
        f"{player['name']} -- {player['position']} ({player['team']}) -- {player['role']}",
        f"Games played: {player['games_played_with_team']} with this team "
        f"/ {player['games_played_season_all_teams']} all teams this season",
    ]
    if player["multi_team_season"]:
        lines.append(
            "Note: traded this season -- 'team' above lists every team he's played for. "
            "The games-played-with-team figure and every trend below are scoped to just "
            "the team whose games this pipeline run ingested; season_value (and its "
            "percentile) uses his full-season, all-teams total."
        )
    if not player["meets_min_sample"]:
        ms = player["min_sample"]
        lines.append(
            f"Sample warning: below the minimum sample for ranking "
            f"({ms['metric']}: {ms['actual']} / {ms['threshold']} needed). "
            "Rankable stats below show 'limited sample' instead of a percentile."
        )
    lines.append("")

    headers = ["Stat", "Season", "Rank", "Last 10", "Career"]
    rows = []
    for stat in player["stats"]:
        rows.append(
            [
                stat["label"],
                _stat_value_cell(stat),
                _stat_rank_cell(stat),
                _trend_cell(stat),
                _career_cell(stat),
            ]
        )
    lines.append(_render_table(headers, rows))

    caveats = [(s["label"], s["caveat"]) for s in player["stats"] if s.get("caveat")]
    if caveats:
        lines.append("")
        lines.append("Caveats:")
        lines.extend(f"  {label}: {caveat}" for label, caveat in caveats)

    return "\n".join(lines)


def format_compare_table(player_a: dict[str, Any], player_b: dict[str, Any]) -> str:
    """Same-position side-by-side comparison. Raises ValueError (caller
    should turn this into a clean CLI error, not a traceback) if the two
    players aren't in the same position group -- comparing a forward's
    raw numbers to a defenseman's isn't a fair comparison in the first
    place (they're not even ranked against the same peer pool), so this
    tool refuses to produce a table that would imply otherwise.
    """
    if player_a["position_group"] != player_b["position_group"]:
        raise ValueError(
            f"Can't compare {player_a['name']} ({player_a['position_group']}) with "
            f"{player_b['name']} ({player_b['position_group']}) -- they're ranked against "
            "different position pools, so a side-by-side comparison would be misleading. "
            "Compare two forwards, two defensemen, or two goalies."
        )

    stats_a = {s["key"]: s for s in player_a["stats"]}
    stats_b = {s["key"]: s for s in player_b["stats"]}
    shared_keys = [s["key"] for s in player_a["stats"] if s["key"] in stats_b]

    header = f"{player_a['name']} vs {player_b['name']} ({player_a['position_group']})"
    headers = ["Stat", player_a["name"], player_b["name"]]
    rows = []
    for key in shared_keys:
        a, b = stats_a[key], stats_b[key]
        rows.append(
            [
                a["label"],
                f"{_stat_value_cell(a)} ({_stat_rank_cell(a)})",
                f"{_stat_value_cell(b)} ({_stat_rank_cell(b)})",
            ]
        )
    return header + "\n" + _render_table(headers, rows)
