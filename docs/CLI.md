# Exploring the data locally

Moved out of the main README (2026-12-18) to keep that file short --
see README.md "Links" for the pointer back here. Nothing in this file
was rewritten in the move.

## Exploring the data locally

There's no server for this -- see "Nightly automation and deployment"
and `docs/ROADMAP.md`: this project runs for $0 and stays static, and a
local HTTP API isn't needed to look at some JSON files. For now there
are two ways to poke at what the pipeline writes to `data/`:

### 1. The `inspect` CLI subcommands

`wingdex-pipeline inspect` reads whatever's already in `data/<league>/`
(run `wingdex-pipeline run` first -- see "Running the pipeline locally")
and prints plain-text tables, readable without knowing what a percentile
or a standard error is. Nothing here writes anything or touches the
network.

```sh
cd pipeline
uv run wingdex-pipeline inspect list                     # every player: position, GP, sample-size flag
uv run wingdex-pipeline inspect player "Dach"             # name (partial match) or numeric player_id
uv run wingdex-pipeline inspect player 8481523
uv run wingdex-pipeline inspect compare "Raymond" "Copp"   # must be the same position group
```

`inspect player` shows each stat's season value, percentile (with a
plain-language tier -- "elite," "above average," etc., a CLI-only
convenience, not part of the data contract), **both** comparison views
(a "Last 10" column for the rolling trend, a "Career" column for the
season-vs-career-baseline view), and any caveats; it also surfaces the
"not enough games yet" / "limited sample" / "traded this season" /
"no prior NHL seasons" / "not enough career data yet" notes described
above rather than hiding them. `inspect compare` refuses to compare
players in
different position groups (a forward vs. a goalie isn't a fair
comparison -- they're not even ranked against the same pool) and prints
a clear error instead of a misleading table.

Add `--json` to any of the three for the raw data instead of a table
(the full validated player document for `player`/`compare`, or a slim
per-player summary list for `list`) -- useful for piping into `jq` or
another script. Run against the committed fixtures by default
(`uv run wingdex-pipeline run --source fixtures` first); run against
real data with `--source live` first instead.

These are read-only and intentionally thin -- see
`pipeline/wingdex_pipeline/inspect.py` and `pipeline/tests/test_inspect.py`.
**If a local server for this is ever added later, it must bind to
127.0.0.1 only and be read-only** -- not planned right now; the Astro dev
server (`cd site && npm run dev`, see "Run the site locally" above) is
the actual local frontend.

### 2. DuckDB and `jq` directly on the files

The derived data is just JSON on disk, so you don't need the CLI at
all. [DuckDB](https://duckdb.org) can query JSON files (including
globs of many files) directly with no import step; its CLI isn't a
pipeline dependency (nothing in `pipeline/pyproject.toml` requires it),
just a handy tool to have around for ad hoc questions -- install it
separately (`brew install duckdb` or see duckdb.org) if you want it.

Top qualified forwards by points per 60, from the per-player metrics
files (`data/nhl/players/*.json`):

```sql
-- run via: duckdb (then paste), or: duckdb -c "<query>"
WITH players AS (SELECT * FROM read_json_auto('data/nhl/players/*.json'))
SELECT name, team, s.season_value AS points_per_60, s.percentile
FROM players, UNNEST(stats) AS t(s)
WHERE position_group = 'forward'
  AND s.key = 'points_per_60'
  AND s.status = 'ranked'
ORDER BY points_per_60 DESC;
```

Raw per-game boxscore totals, straight from the ingested game files
(`data/nhl/det/games/*.json`) -- no derived stats involved, just
reading what was actually recorded:

```sql
SELECT sk.name, SUM(sk.shots_on_goal) AS shots, SUM(sk.toi_seconds) / 60.0 AS minutes
FROM read_json_auto('data/nhl/det/games/*.json') g, UNNEST(g.skaters) AS t(sk)
GROUP BY sk.name
ORDER BY shots DESC;
```

For a single player file, plain `jq` is often faster than firing up
DuckDB:

```sh
jq '{name, team, multi_team_season}' data/nhl/players/8481523.json
jq '.stats[] | {label, season_value, percentile, trend: .trend.direction_label}' \
  data/nhl/players/8481523.json
```

