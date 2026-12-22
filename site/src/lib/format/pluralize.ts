// Tiny shared pluralization helper -- "1 game" vs "3 games", "1 pt" vs
// "3 pts", "1 hit" vs "3 hits", "1 shot faced" vs "3 shots faced". Several
// modules used to spell this out by hand (and missed a few spots, showing
// "1 pts"/"1 hits"/"1 games played" -- see the owner's copy review), so
// this is one place to get it right instead of N ad-hoc ternaries.
export function pluralize(count: number, singular: string, plural: string = `${singular}s`): string {
  return count === 1 ? singular : plural;
}

/** "3 games" / "1 game" -- the common "{count} {word}" shape. */
export function countWithUnit(count: number, singular: string, plural: string = `${singular}s`): string {
  return `${count} ${pluralize(count, singular, plural)}`;
}
