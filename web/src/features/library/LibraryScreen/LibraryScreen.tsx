import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ApiError } from '../../../api/client';
import { useDocuments, useFacets, useIndexStatus, useStats } from '../../../api/hooks';
import type { FacetsResponse, LibraryDocument, TaxonomyEntry } from '../../../api/types';
import { EmptyState } from '../../../components/patterns/EmptyState/EmptyState';
import { ErrorState } from '../../../components/patterns/ErrorState/ErrorState';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import type { MenuItem } from '../../../components/patterns/Menu/Menu';
import { Button } from '../../../components/primitives/Button/Button';
import { Chip } from '../../../components/primitives/Chip/Chip';
import { PageHeader } from '../../../components/primitives/PageHeader/PageHeader';
import { Segmented } from '../../../components/primitives/Segmented/Segmented';
import { Skeleton } from '../../../components/primitives/Skeleton/Skeleton';
import { cn } from '../../../lib/cn';
import { formatShortDate } from '../../../lib/formatDate';
import { IndexNotReadyScreen } from '../../search/IndexNotReadyScreen/IndexNotReadyScreen';
import { LibraryBar } from '../LibraryBar/LibraryBar';
import { LibraryEntry } from '../LibraryEntry/LibraryEntry';
import { offered } from '../LibraryFilters/facets';
import { LibraryFilters, datesReversed, type ExtraFilters } from '../LibraryFilters/LibraryFilters';
import { SORT_CHOICES, choiceFor, groupDocuments, type LedgerGroup } from './librarySort';
import { useLibraryUrlState, type LibraryQuery, type LibraryView } from './useLibraryUrlState';
import { usePhoneViewport } from '../../../hooks/usePhoneViewport';
import styles from './LibraryScreen.module.css';

const VIEW_OPTIONS = [
  { value: 'list', label: 'List' },
  { value: 'grid', label: 'Grid' },
];

const SKELETON_ROWS = 8;

/** How long typing must pause before the library searches on its own. */
const SEARCH_PAUSE_MS = 280;

function nameFor(entries: ReadonlyArray<TaxonomyEntry>, id: number): string {
  return entries.find((e) => e.id === id)?.name ?? `#${id}`;
}

function dateLabel(iso: string): string {
  const formatted = formatShortDate(iso);
  return formatted === '—' ? iso : formatted;
}

function hasText(value: string | null | undefined): value is string {
  return value != null && value !== '';
}

function countDocuments(total: number): string {
  return `${total.toLocaleString('en-GB')} ${total === 1 ? 'document' : 'documents'}`;
}

interface ActiveChip {
  key: string;
  label: string;
  remove: Partial<LibraryQuery>;
}

/** What narrows the list beyond the kind: each is a chip that takes itself off. */
function activeChips(query: LibraryQuery, facets: FacetsResponse | undefined): ActiveChip[] {
  const chips: ActiveChip[] = [];
  if (hasText(query.query)) chips.push({ key: 'text', label: `“${query.query}”`, remove: { query: null } });
  if (query.correspondent_id != null) {
    chips.push({
      key: 'sender',
      label: facets === undefined ? 'Sender' : nameFor(facets.correspondents, query.correspondent_id),
      remove: { correspondent_id: null },
    });
  }
  for (const id of query.tag_ids) {
    chips.push({
      key: `tag-${id}`,
      label: facets === undefined ? 'Tag' : nameFor(facets.tags, id),
      remove: { tag_ids: query.tag_ids.filter((t) => t !== id) },
    });
  }
  if (hasText(query.date_from)) {
    chips.push({ key: 'from', label: `From ${dateLabel(query.date_from)}`, remove: { date_from: null } });
  }
  if (hasText(query.date_to)) {
    chips.push({ key: 'to', label: `To ${dateLabel(query.date_to)}`, remove: { date_to: null } });
  }
  return chips;
}

function SkeletonRows(): React.ReactElement {
  return (
    <div className={styles['skeletons']} aria-hidden="true">
      {Array.from({ length: SKELETON_ROWS }, (_, i) => (
        <div key={i} className={styles['skeleton-row']}>
          <Skeleton className={styles['skeleton-thumb']!} />
          <div className={styles['skeleton-text']}>
            <Skeleton variant="text" width="wide" />
            <Skeleton variant="text" width="narrow" />
          </div>
        </div>
      ))}
    </div>
  );
}

/**
 * The Library: every indexed document as a ledger, grouped by what it is ordered by.
 * All state lives in the URL, so a view can be shared and Back returns to it.
 * Every change but paging goes back to page 1, so narrowing never strands anyone on an empty page.
 */
export function LibraryScreen(): React.ReactElement {
  const { query, view, setQuery, setView, searchString } = useLibraryUrlState();
  const phone = usePhoneViewport();
  const [filtersOpen, setFiltersOpen] = useState(false);

  const documents = useDocuments(query);
  const facets = useFacets().data;
  const totalIndexed = useStats().data?.document_count;
  const rebuilding = useIndexStatus().data?.rebuilding != null;

  const urlText = query.query ?? '';
  const [searchText, setSearchText] = useState(urlText);
  const pause = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => {
    clearTimeout(pause.current);
    setSearchText(urlText);
  }, [urlText]);
  useEffect(() => () => clearTimeout(pause.current), []);

  function change(patch: Partial<LibraryQuery>, options?: { replace?: boolean }): void {
    setQuery({ ...query, ...patch, page: 1 }, options);
  }

  function search(text: string, options?: { replace?: boolean }): void {
    clearTimeout(pause.current);
    const trimmed = text.trim();
    if (trimmed === '') setSearchText('');
    change({ query: trimmed === '' ? null : trimmed }, options);
  }

  // The timer fires later than the render that set it, so it must call the latest search.
  const latestSearch = useRef(search);
  latestSearch.current = search;

  // Searching while typing replaces one history entry rather than adding one per pause.
  function typeSearch(text: string): void {
    setSearchText(text);
    clearTimeout(pause.current);
    if (text.trim() === '' || text.trim() === urlText) return;
    pause.current = setTimeout(() => latestSearch.current(text, { replace: urlText !== '' }), SEARCH_PAUSE_MS);
  }

  // Paging leaves the screen where it is, so the new page starts at the top of the Library and its first heading is read out.
  // The jump is instant: Safari drops a smooth scroll when the page's height changes under it, as a new page does.
  const results = useRef<HTMLDivElement>(null);
  const pageMoved = useRef(false);
  function goToPage(page: number): void {
    pageMoved.current = true;
    window.scrollTo(0, 0);
    setQuery({ ...query, page });
  }
  const pageSettled = documents.data !== undefined && !documents.isPlaceholderData;
  useEffect(() => {
    if (!pageMoved.current || !pageSettled) return;
    pageMoved.current = false;
    // Under an order with no headings the first result takes the focus instead.
    results.current?.querySelector<HTMLElement>('h2, a')?.focus({ preventScroll: true });
  }, [pageSettled, query.page]);

  const total = documents.data?.total ?? 0;
  const pageSize = documents.data?.page_size ?? query.page_size;
  const pageCount = Math.max(1, Math.ceil(total / pageSize));
  const chips = useMemo(() => activeChips(query, facets), [query, facets]);
  const kindActive = query.document_type_id != null;
  const filtered = chips.length > 0 || kindActive;
  const extraCount = chips.filter((c) => c.key !== 'text').length;

  // Past the last page there is nothing to show: land on the last one without a history entry.
  // Placeholder data is the previous query's, so its total says nothing about this page.
  const pastEnd = documents.data !== undefined && !documents.isPlaceholderData && query.page > pageCount;
  useEffect(() => {
    if (pastEnd) setQuery({ ...query, page: pageCount }, { replace: true });
  }, [pastEnd, pageCount, query, setQuery]);

  const kinds: TaxonomyEntry[] = useMemo(
    () => (facets === undefined ? [] : offered(facets.document_types, query.document_type_id == null ? [] : [query.document_type_id])),
    [facets, query.document_type_id],
  );
  const chosenKind = query.document_type_id == null ? undefined : kinds.find((k) => k.id === query.document_type_id);
  const searchCount = kindActive ? (chosenKind?.count ?? totalIndexed) : totalIndexed;
  const kindLabel = kindActive ? (chosenKind?.name ?? 'Kind') : 'All kinds';
  const kindItems: MenuItem[] = [
    { id: '', label: 'All kinds', ...(totalIndexed === undefined ? {} : { count: totalIndexed }) },
    ...kinds.map((k) => ({ id: String(k.id), label: k.name, ...(k.count === undefined ? {} : { count: k.count }) })),
  ];

  function chooseKind(id: string): void {
    change({ document_type_id: id === '' ? null : Number(id) });
  }

  function chooseSort(id: string): void {
    const choice = SORT_CHOICES.find((c) => c.id === id);
    if (choice !== undefined) change({ sort: choice.sort, descending: choice.descending });
  }

  function clearAll(): void {
    change({ query: null, correspondent_id: null, document_type_id: null, tag_ids: [], date_from: null, date_to: null });
  }

  const extra: ExtraFilters = {
    correspondent_id: query.correspondent_id ?? null,
    tag_ids: query.tag_ids,
    date_from: query.date_from ?? null,
    date_to: query.date_to ?? null,
  };

  // Placeholder data is still in the order it was fetched in: group and label it by that order
  // until the new one arrives, or its headings would not match its rows.
  const [settledSort, setSettledSort] = useState(query.sort);
  if (documents.data !== undefined && !documents.isPlaceholderData && settledSort !== query.sort) {
    setSettledSort(query.sort);
  }
  const shownSort = documents.isPlaceholderData ? settledSort : query.sort;
  const groups = useMemo(
    () => groupDocuments(documents.data?.documents ?? [], shownSort),
    [documents.data, shownSort],
  );

  function body(): React.ReactNode {
    if (documents.isLoading) {
      return (
        <>
          <LoadingState label="Loading documents" />
          <SkeletonRows />
        </>
      );
    }
    if (documents.isError && documents.data === undefined) {
      const error = documents.error;
      const status = error instanceof ApiError ? error.status : undefined;
      if (status === 503) {
        return <IndexNotReadyScreen subject="library" onRetry={() => void documents.refetch()} retrying={documents.isFetching} />;
      }
      if (status === 422) {
        return (
          <ErrorState
            message={datesReversed(query.date_from ?? null, query.date_to ?? null) ? 'The start date is after the end date.' : 'Those filters cannot be used together.'}
            detail="Change or clear the dates to see documents."
            retryLabel="Clear dates"
            onRetry={() => change({ date_from: null, date_to: null })}
          />
        );
      }
      return (
        <ErrorState message="Could not load documents." detail="Try again in a moment." onRetry={() => void documents.refetch()} />
      );
    }
    if (total === 0 && !pastEnd) {
      return filtered ? (
        <EmptyState
          message="No documents match."
          description="Widen the search or take a filter off."
          action={
            <Button variant="secondary" onClick={clearAll}>
              Clear filters
            </Button>
          }
        />
      ) : rebuilding ? (
        <EmptyState message="The index is being rebuilt." description="Documents come back here as they are indexed again." />
      ) : (
        <EmptyState message="The library is empty." description="Documents appear here once they have been indexed." />
      );
    }
    if (pastEnd) return null;
    const entry = (doc: LibraryDocument): React.ReactElement => (
      <LibraryEntry key={doc.id} document={doc} to={`/library/document/${doc.id}${searchString}`} view={view} sort={shownSort} />
    );
    const heading = (group: LedgerGroup, className: string | undefined): React.ReactElement => (
      <h2 tabIndex={-1} className={className} title={group.sub === null ? group.label ?? undefined : `${group.label} ${group.sub}`}>
        {group.label}
        {group.sub !== null && (
          <>
            {' '}
            <span className={styles['sub']}>{group.sub}</span>
          </>
        )}
      </h2>
    );
    const stale = documents.isPlaceholderData && styles['stale'];
    // Months run on from one to the next; a sender or a kind is a set of its own, so it starts a row.
    const flowing = view === 'grid' && (shownSort === 'created' || shownSort === 'title');
    return (
      <>
        {flowing ? (
          // One grid for the whole page, so a month of one card does not take a row of its own:
          // a group's heading rides above its first card, and every card keeps the room for one.
          <div
            ref={results}
            className={cn(styles['groups'], styles['cards'], groups.some((g) => g.label !== null) && styles['labelled'], stale)}
          >
            {groups.flatMap((group) =>
              group.documents.map((doc, i) => (
                <div key={doc.id} className={styles['cell']}>
                  {i === 0 && group.label !== null && heading(group, styles['mark'])}
                  {entry(doc)}
                </div>
              )),
            )}
          </div>
        ) : (
          <div ref={results} className={cn(styles['groups'], stale)}>
            {groups.map((group) => (
              <section
                key={group.key}
                className={styles['group']}
                {...(group.label === null ? {} : { 'aria-label': group.sub === null ? group.label : `${group.label} ${group.sub}` })}
              >
                {group.label !== null &&
                  heading(group, cn(styles['heading'], view === 'grid' ? styles['set'] : styles['gutter']))}
                <div className={view === 'grid' ? styles['cards'] : undefined}>{group.documents.map(entry)}</div>
              </section>
            ))}
          </div>
        )}
        {pageCount > 1 && (
          <nav className={styles['pager']} aria-label="Pages">
            <Button variant="secondary" disabled={query.page <= 1} onClick={() => goToPage(query.page - 1)}>
              Previous
            </Button>
            <span className={styles['page-status']}>
              Page {query.page.toLocaleString('en-GB')} of {pageCount.toLocaleString('en-GB')}
            </span>
            <Button variant="secondary" disabled={query.page >= pageCount} onClick={() => goToPage(query.page + 1)}>
              Next
            </Button>
          </nav>
        )}
      </>
    );
  }

  const description =
    documents.data === undefined
      ? undefined
      : filtered
        ? `${total.toLocaleString('en-GB')} matching ${total === 1 ? 'document' : 'documents'}`
        : countDocuments(total);

  return (
    <div className={styles['screen']}>
      <PageHeader
        title="Library"
        description={description}
        actions={
          <>
            <Segmented label="View" options={VIEW_OPTIONS} value={view} onChange={(v) => setView(v as LibraryView)} />
            <Button variant="secondary" onClick={() => setFiltersOpen(true)}>
              {extraCount > 0 ? `Filters (${extraCount})` : 'Filters'}
            </Button>
          </>
        }
      />

      {phone && (
        <div className={styles['kinds']} role="group" aria-label="Show">
          <Chip
            selected={!kindActive}
            onClick={() => chooseKind('')}
            {...(totalIndexed === undefined ? {} : { count: totalIndexed })}
          >
            All
          </Chip>
          {kinds.map((k) => (
            <Chip
              key={k.id}
              selected={k.id === query.document_type_id}
              onClick={() => chooseKind(String(k.id))}
              {...(k.count === undefined ? {} : { count: k.count })}
            >
              {k.name}
            </Chip>
          ))}
        </div>
      )}

      {chips.length > 0 && (
        <div className={styles['chips']}>
          {chips.map((chip) => (
            <Chip key={chip.key} selected onRemove={() => change(chip.remove)} removeLabel={`Remove ${chip.label}`}>
              {chip.label}
            </Chip>
          ))}
          <Button variant="ghost" size="small" onClick={clearAll}>
            Clear all
          </Button>
        </div>
      )}

      <div className={styles['results']} aria-busy={documents.isPlaceholderData}>{body()}</div>

      <LibraryBar
        searchText={searchText}
        onSearchTextChange={typeSearch}
        onSearch={search}
        searchPlaceholder={searchCount === undefined ? 'Search' : `Search ${searchCount.toLocaleString('en-GB')} documents`}
        {...(phone ? {} : { kind: { label: kindLabel, items: kindItems, selected: kindActive ? String(query.document_type_id) : '', onSelect: chooseKind } })}
        sort={choiceFor(query.sort, query.descending)}
        onSortSelect={chooseSort}
      />

      <LibraryFilters
        isOpen={filtersOpen}
        onClose={() => setFiltersOpen(false)}
        facets={facets}
        filters={extra}
        onApply={(filters) => change(filters)}
      />
    </div>
  );
}
