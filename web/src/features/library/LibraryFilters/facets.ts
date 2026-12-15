import type { TaxonomyEntry } from '../../../api/types';

/** A facet entry as the API returns it: the shared type does not yet name its document count. */
export type FacetEntry = TaxonomyEntry & { count?: number };

/** Options worth offering: a facet that matches nothing is left out unless it is already chosen. */
export function offered(entries: ReadonlyArray<FacetEntry>, chosen: ReadonlyArray<number>): FacetEntry[] {
  return entries.filter((entry) => entry.count !== 0 || chosen.includes(entry.id));
}

/** `Name (4)`, or the bare name when the count is unknown. */
export function withCount(entry: FacetEntry): string {
  return entry.count === undefined ? entry.name : `${entry.name} (${entry.count})`;
}
