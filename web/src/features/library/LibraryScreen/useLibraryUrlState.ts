import { useCallback, useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import type { DocumentsQuery } from '../../../api/types';
import { DEFAULT_SORT, defaultDescending, type SortKey } from './librarySort';

/** The library page size: must match the backend default. */
const PAGE_SIZE = 24;

export type LibraryView = 'grid' | 'list';

/** A DocumentsQuery whose sort may also be `sender` or `type`. */
export type LibraryQuery = Omit<DocumentsQuery, 'sort'> & { sort: SortKey };

const VALID_SORTS: ReadonlySet<string> = new Set<SortKey>(['created', 'title', 'sender', 'type']);

function isSortKey(value: string): value is SortKey {
  return VALID_SORTS.has(value);
}

function toPositiveInt(value: string | null): number | null {
  if (value === null) return null;
  const n = Number.parseInt(value, 10);
  return Number.isFinite(n) && n > 0 ? n : null;
}

function paramsToQuery(params: URLSearchParams): LibraryQuery {
  const sortRaw = params.get('sort');
  const sort: SortKey = sortRaw !== null && isSortKey(sortRaw) ? sortRaw : DEFAULT_SORT;
  const desc = params.get('desc');
  return {
    page: toPositiveInt(params.get('page')) ?? 1,
    page_size: PAGE_SIZE,
    sort,
    descending: desc === null ? defaultDescending(sort) : desc !== '0',
    query: params.get('q'),
    correspondent_id: toPositiveInt(params.get('corr')),
    document_type_id: toPositiveInt(params.get('type')),
    tag_ids: params
      .getAll('tag')
      .map((t) => Number.parseInt(t, 10))
      .filter((n) => Number.isFinite(n) && n > 0),
    date_from: params.get('from'),
    date_to: params.get('to'),
  };
}

/** Defaults are left out, so `/library` stays bare until something is chosen. */
function queryToParams(query: LibraryQuery, view: LibraryView): URLSearchParams {
  const params = new URLSearchParams();
  if (query.query != null && query.query !== '') params.set('q', query.query);
  if (query.document_type_id != null) params.set('type', String(query.document_type_id));
  if (query.correspondent_id != null) params.set('corr', String(query.correspondent_id));
  for (const tag of query.tag_ids) params.append('tag', String(tag));
  if (query.date_from != null && query.date_from !== '') params.set('from', query.date_from);
  if (query.date_to != null && query.date_to !== '') params.set('to', query.date_to);
  if (query.sort !== DEFAULT_SORT) params.set('sort', query.sort);
  if (query.descending !== defaultDescending(query.sort)) params.set('desc', query.descending ? '1' : '0');
  if (query.page > 1) params.set('page', String(query.page));
  if (view === 'grid') params.set('view', 'grid');
  return params;
}

export interface LibraryUrlState {
  query: LibraryQuery;
  view: LibraryView;
  /** `replace` swaps the current history entry instead of adding one. */
  setQuery: (next: LibraryQuery, options?: { replace?: boolean }) => void;
  setView: (next: LibraryView) => void;
  /** `?q=invoice&tag=5` style suffix, or `''`; for links that keep the parent state. */
  searchString: string;
}

/** Binds the library's query and view to the URL. */
export function useLibraryUrlState(): LibraryUrlState {
  const [searchParams, setSearchParams] = useSearchParams();

  const query = useMemo(() => paramsToQuery(searchParams), [searchParams]);
  const view: LibraryView = searchParams.get('view') === 'grid' ? 'grid' : 'list';

  const setQuery = useCallback(
    (next: LibraryQuery, options?: { replace?: boolean }) => {
      setSearchParams(queryToParams(next, view), { replace: options?.replace === true });
    },
    [setSearchParams, view],
  );

  const setView = useCallback(
    (next: LibraryView) => {
      setSearchParams(queryToParams(query, next));
    },
    [setSearchParams, query],
  );

  const searchString = searchParams.toString();
  return { query, view, setQuery, setView, searchString: searchString === '' ? '' : `?${searchString}` };
}
