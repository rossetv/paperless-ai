import type { TaxonomyEntry } from '../../../api/types';

/** Options worth offering: a facet that matches nothing is left out unless it is already chosen. */
export function offered(entries: ReadonlyArray<TaxonomyEntry>, chosen: ReadonlyArray<number>): TaxonomyEntry[] {
  return entries.filter((entry) => entry.count !== 0 || chosen.includes(entry.id));
}

/** `Name (4)`, or the bare name when the count is unknown. */
export function withCount(entry: TaxonomyEntry): string {
  return entry.count === undefined ? entry.name : `${entry.name} (${entry.count})`;
}
