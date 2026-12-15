/**
 * URL-parameter parser for search state, shared by `useSearchUrlState` (the
 * search page's live binding) and `DocumentScreen` (which reads a frozen
 * `parentSearch` string).
 */

import type { FilterRequest } from '../api/types';

/** Parse a string into a positive integer, or null if not a positive int. */
function toPositiveInt(value: string | null): number | null {
  if (value === null) return null;
  const n = Number.parseInt(value, 10);
  return Number.isFinite(n) && n > 0 ? n : null;
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

/** A `YYYY-MM-DD` date, or null for anything else a link may hold. */
function toDate(value: string | null): string | null {
  return value !== null && ISO_DATE.test(value) && !Number.isNaN(Date.parse(value)) ? value : null;
}

/**
 * Derive a `FilterRequest` from a `URLSearchParams`. Dates the server would
 * refuse are put right here: one that is not a date is dropped, and a range
 * given the wrong way round is put in order.
 */
export function paramsToFilters(params: URLSearchParams): FilterRequest {
  const from = toDate(params.get('from'));
  const to = toDate(params.get('to'));
  const reversed = from !== null && to !== null && from > to;
  return {
    tag_ids: params
      .getAll('tag')
      .map((t) => Number.parseInt(t, 10))
      .filter((n) => Number.isFinite(n) && n > 0),
    correspondent_id: toPositiveInt(params.get('corr')),
    document_type_id: toPositiveInt(params.get('type')),
    date_from: reversed ? to : from,
    date_to: reversed ? from : to,
  };
}

export interface ParsedSearchParams {
  /** The query string (empty string when absent). */
  query: string;
  /** The filter state, derived from the URL params. */
  filters: FilterRequest;
}

/**
 * Parse a raw search-param string (e.g. `"?q=invoice&type=10"`) into
 * `{ query, filters }`.
 *
 * The leading `?` is stripped automatically if present. Returns empty-string
 * query and empty filters when the input is blank or contains no recognised
 * params.
 */
export function parseSearchParams(raw: string): ParsedSearchParams {
  const normalised = raw.startsWith('?') ? raw.slice(1) : raw;
  const params = new URLSearchParams(normalised);
  return {
    query: params.get('q') ?? '',
    filters: paramsToFilters(params),
  };
}
