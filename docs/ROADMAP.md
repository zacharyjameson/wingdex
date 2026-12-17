# Roadmap

This is a list of work that is explicitly **deferred**, not forgotten.
Nothing here is built yet. It's written down so later phases don't
accidentally re-litigate scope decisions already made, and so a future
contributor (including a future version of whoever is reading this) can
tell "we decided not to do this yet" apart from "nobody thought of this."

## Operating principle

**wingdex stays a static site, free of secrets, run for $0.** Every item
below, if and when it's ever built, has to fit inside that constraint:
GitHub Actions (free tier) for the pipeline, GitHub Pages for hosting, no
paid APIs, no servers, no secrets committed or required. If a deferred
item can't be done that way, the right response is to say so and scope
it down -- not to quietly introduce a paid dependency, a server, or a
secret to make it work.

## Deferred items

- **Prior seasons on player pages -- partly built.** Every rankable
  skater/goalie stat now carries a `career` view (see the main README's
  "Season vs. career baseline" section and `metrics/career.py`): a
  single ratio-of-sums rate across every prior completed regular
  season, compared against this season's own rate, with an honest
  status for a true rookie (`no_prior_seasons`) or a career too short
  to trust yet (`not_enough_career_data`). **Still deferred:** any
  actual multi-season history chart or table (season-by-season rows a
  reader could scroll through) -- the career view is a single number,
  not a timeline. Also deferred: a league-wide percentile *over time*
  (comparing this season's percentile against where he historically
  ranked, season by season) -- no historical peer-pool snapshots exist
  or are planned to be stored, so "percentile" only ever means
  "percentile against this season's league," never a prior one. A
  shorter "last 3 seasons" baseline (instead of full career) is a
  plausible later variant if full-career norms turn out to wash out
  real recent form changes (aging curves, role changes) -- not built.

- **PWHL / Detroit Clutch full pipeline.** Only a Phase 0 data probe
  exists (`docs/DATA-SOURCES.md` section 3) confirming the
  HockeyTech/LeagueStat feed's shape and its real gaps (no per-game
  skater TOI, no giveaways/takeaways at game granularity). The
  league-capability config (`config/leagues.json`) already has a
  `pwhl` entry with `status: "probed_only"` specifically so this can be
  added later without restructuring the schema -- see "Adding a new
  league" in the main README. Not built.

- **Lines derived from shift data.** The home page's "lines of the
  night" are planned (Phase 3) to be hand-maintained
  (`data/lines.yml`), not algorithmically inferred from shift-chart
  data. Actually deriving real deployed line combinations from raw
  shift data is a materially harder data problem (shift overlaps,
  special teams, mid-game juggling) and is out of scope for v1 and for
  this roadmap item until explicitly prioritized.

- **Expected-goals (xG) models.** No shot-quality or expected-goals
  modeling exists or is planned near-term. This would require either a
  licensed shot-location dataset or building a model from the NHL's own
  play-by-play shot coordinates, plus a whole additional honesty
  discussion (xG models are easy to overstate confidence in). Deferred.

- **Contract / salary analysis.** Explicitly out of scope for this
  project. Salary data is a different licensing and sourcing problem
  from on-ice stats, and "is this player worth his contract" is a
  different (and more opinion-laden) product than "how is this player
  performing" to begin with.

- **Deployment / TOI-context analysis.** Things like zone-start
  percentage, quality-of-competition, or quality-of-teammates
  adjustments. These make a per-60 rate more interpretable but add real
  modeling complexity and a new layer of "trust me" that the plain-
  language philosophy of this project is cautious about introducing
  without a clear plan for explaining it honestly.

- **"Defensive pylon" style archetype.** Considered alongside the other
  style archetypes (`metrics/style.py`) and explicitly NOT built: a
  genuinely weak defensive player (not just a quiet one -- that's
  `under_the_radar`/`cardio_merchant`, and a bad-on-ice-results quiet
  player over a last-10 window is `defensive_black_hole`) is a claim
  this pipeline can't honestly support with box-score stats alone -- it
  would need on-ice/shift data (who's on the ice for shot attempts
  against, zone starts, etc.) this pipeline doesn't have. Revisit only
  if/when real on-ice data becomes available.

- **A separate Databricks lab project.** Explicitly noted here because
  it has come up in conversation: **this is a different project**, not
  part of wingdex, and not something wingdex's $0/static/secret-free
  constraint applies to (nor should wingdex's constraint be loosened to
  accommodate it). Mentioned only so it isn't confused with a wingdex
  roadmap item.

- **A mobile app.** No plans beyond a responsive static site. A native
  or wrapped mobile app is a different distribution model with its own
  costs (app store accounts, review processes, possibly real money) that
  would conflict with the $0 constraint unless scoped very carefully --
  not pursued.
