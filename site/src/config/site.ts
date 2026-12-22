// Site branding, in ONE place (owner-requested, D4): the header's site
// name, every page's <title>, and the footer all read from here instead
// of each hardcoding the string "wingdex" separately. A rename (one is
// pending -- see CLAUDE.md) is then a one-line change, not a grep-and-
// replace across Layout.astro/Header.astro/Footer.astro.
//
// Deliberately plain TypeScript constants, not a data/ file read at
// build time: this is site branding copy, not pipeline-derived data, so
// it doesn't belong on the pipeline/site data contract (data/*.json) --
// see docs/ARCHITECTURE.md's "pipeline writes data, site reads data"
// boundary. It's still the single source other modules import from,
// which is the actual requirement.
export const SITE_NAME = "wingdex";
export const SITE_TAGLINE = "Detroit hockey, by the numbers";
