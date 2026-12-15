import { useCallback, useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import type { FilterRequest } from '../../api/types';
import { paramsToFilters } from '../../lib/parseSearchParams';
import { scopeIds } from './ask';

export const EMPTY_FILTERS: FilterRequest = {
  tag_ids: [],
  correspondent_id: null,
  document_type_id: null,
  date_from: null,
  date_to: null,
};

/** The documents a question is kept to, one `doc` param each. */
export function documentIdsOf(params: URLSearchParams): number[] {
  return scopeIds(params.getAll('doc').map((id) => Number(id)));
}

/** Default values are omitted so `/` stays `/` until the user submits a query. */
function buildParams(query: string, filters: FilterRequest, documentIds: readonly number[]): URLSearchParams {
  const params = new URLSearchParams();
  if (query !== '') params.set('q', query);
  if (filters.document_type_id != null)
    params.set('type', String(filters.document_type_id));
  if (filters.correspondent_id != null)
    params.set('corr', String(filters.correspondent_id));
  for (const tag of filters.tag_ids) params.append('tag', String(tag));
  if (filters.date_from != null && filters.date_from !== '')
    params.set('from', filters.date_from);
  if (filters.date_to != null && filters.date_to !== '')
    params.set('to', filters.date_to);
  for (const id of scopeIds(documentIds)) params.append('doc', String(id));
  return params;
}

/** The Ask path for a question, as `/?q=…`. */
export function askPath(query: string, filters: FilterRequest, documentIds: readonly number[]): string {
  const search = buildParams(query, filters, documentIds).toString();
  return search === '' ? '/' : `/?${search}`;
}

export interface SetQueryOptions {
  /** The filters to ask under; the current ones when omitted. */
  filters?: FilterRequest;
  /** The documents the question is kept to; the current ones when omitted. */
  documentIds?: readonly number[];
  /** Replaces the history entry instead of adding one, as a follow-up in the same thread does. */
  replace?: boolean;
}

export interface SearchUrlState {
  query: string;
  filters: FilterRequest;
  /** The documents the question is kept to; empty for the whole archive. */
  documentIds: number[];
  /** Trims the query and keeps the current filters. */
  setQuery: (next: string, options?: SetQueryOptions) => void;
  /** Keeps the current query and document scope. */
  setFilters: (next: FilterRequest) => void;
  /** The current search string including the `?`, or `''`. */
  searchString: string;
}

/**
 * Binds the search page's query, filters and document scope to the URL, its
 * single source of truth. Param names match `useLibraryUrlState` so filter
 * URLs carry across.
 */
export function useSearchUrlState(): SearchUrlState {
  const [searchParams, setSearchParams] = useSearchParams();

  const query = searchParams.get('q') ?? '';
  const filters = useMemo(() => paramsToFilters(searchParams), [searchParams]);
  const documentIds = useMemo(() => documentIdsOf(searchParams), [searchParams]);

  const setQuery = useCallback(
    (next: string, options: SetQueryOptions = {}) => {
      setSearchParams(buildParams(next.trim(), options.filters ?? filters, options.documentIds ?? documentIds), {
        replace: options.replace === true,
      });
    },
    [setSearchParams, filters, documentIds],
  );

  const setFilters = useCallback(
    (next: FilterRequest) => {
      setSearchParams(buildParams(query, next, documentIds));
    },
    [setSearchParams, query, documentIds],
  );

  const searchString = searchParams.toString();
  return {
    query,
    filters,
    documentIds,
    setQuery,
    setFilters,
    searchString: searchString === '' ? '' : `?${searchString}`,
  };
}
