/** Transcript word ends are estimates, not guaranteed acoustic silence.
 * Leave room for trailing consonants and the next word's initial breath.
 * This applies to pause removal only; precise manual cuts stay untouched.
 */
export function speechPauseCut(previousEnd: number, nextStart: number) {
  if (!Number.isFinite(previousEnd) || !Number.isFinite(nextStart)) return null;
  const start = previousEnd + .2;
  const end = nextStart - .08;
  return end - start >= .05 ? { start, end } : null;
}
