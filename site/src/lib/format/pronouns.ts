import type { League } from "../paths.js";

// Pronoun fix (2026-12-23): every player-facing sentence on this site used
// to hardcode he/him/his, including on PWHL (Detroit Clutch) pages -- wrong
// for a league of women. Text that needs a pronoun now carries a literal
// placeholder token (`{his}`, `{him}`, `{he}`, `{He}`, `{His}`, `{himself}`,
// `{Himself}`) instead of the hardcoded word, and this module resolves those
// tokens to the right word for the league once `league` is known. A
// contraction like "he's" is written as `{he}'s` (the token ends right
// before the apostrophe) rather than needing its own `{he's}` token --
// `{he}` resolves to "he"/"she" and the literal `'s` passes through
// unchanged, giving "he's"/"she's" either way. This lives in site/, not
// pipeline/, because every affected string is either `config/labels.json`
// (hand-maintained display text, republished verbatim to `data/labels.json`
// -- the pipeline never rewrites its content) or a literal string inside a
// TS/Astro display-text helper; no stat/pipeline logic needed to change.
// (The pipeline DOES have one small, separate pronoun fix of its own --
// metrics/career.py's career_direction_labels/career_too_few_events_label --
// for text it computes and writes directly into a player's own JSON
// document, which this module has no reach into.)
//
// `his` covers two different grammatical roles for "he" (the possessive
// determiner in "his position" AND, informally, the possessive pronoun) --
// both map to "her" for "she" too, so one `{his}` token is correct either
// way and this module never needs to distinguish them.
const PRONOUNS: Record<League, Record<string, string>> = {
  nhl: {
    he: "he",
    him: "him",
    his: "his",
    He: "He",
    Him: "Him",
    His: "His",
    HE: "HE",
    himself: "himself",
    Himself: "Himself",
  },
  pwhl: {
    he: "she",
    him: "her",
    his: "her",
    He: "She",
    Him: "Her",
    His: "Her",
    HE: "SHE",
    himself: "herself",
    Himself: "Herself",
  },
};

// `{HE}` (all-caps) is the one spot (ShotZoneSection's block_caveat text)
// that leans on capitalization for emphasis in plain prose -- "shots HE
// took" vs. "shots he blocked" -- rather than any markup.
const PRONOUN_TOKEN = /\{(himself|Himself|HE|he|him|his|He|Him|His)\}/g;

/** Replaces every `{he}`/`{him}`/`{his}`/... placeholder token in `text`
 * with the word appropriate to `league` -- he/him/his for the NHL, she/her/
 * her for the PWHL. Leaves everything else (including OTHER `{...}`
 * templating placeholders this site already uses, like `{avg}` or
 * `{comparison}`) untouched, since the regex only matches the known
 * pronoun-word list. */
export function resolvePronouns(text: string, league: League): string {
  const table = PRONOUNS[league];
  return text.replace(PRONOUN_TOKEN, (_match, token: string) => table[token] ?? token);
}

/** Same substitution, applied recursively to every string leaf of an
 * arbitrary JSON-like value -- used once, on the whole parsed labels.json
 * document, so every nested info/form/style/deployment/line_effectiveness
 * string gets the right pronoun without hunting down each call site
 * individually. Non-string leaves (numbers, booleans, null) pass through
 * unchanged; arrays and plain objects are walked, not replaced. */
export function resolvePronounsDeep<T>(value: T, league: League): T {
  if (typeof value === "string") {
    return resolvePronouns(value, league) as unknown as T;
  }
  if (Array.isArray(value)) {
    return value.map((item) => resolvePronounsDeep(item, league)) as unknown as T;
  }
  if (value !== null && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      out[key] = resolvePronounsDeep(item, league);
    }
    return out as T;
  }
  return value;
}
