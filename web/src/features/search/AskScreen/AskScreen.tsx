/**
 * The Ask screen: the idle start, then a thread of questions and answers.
 *
 * The URL holds the newest question, its filters and its document scope, so a
 * link asks it again. A follow-up replaces that URL rather than adding a
 * history entry, and carries the thread's last turns as history. Back, or a
 * link back from a document, shows the kept thread without asking again.
 *
 * The earlier turns are not in the URL: the server reads a follow-up against
 * their answers, which a link cannot hold, so a reload or a shared link asks
 * the newest question on its own, as the start of a new thread.
 */

import React from 'react';
import { useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { useRetryWhenIndexReady } from '../useRetryWhenIndexReady';
import { ME_QUERY_KEY, useDocument, useFacets, useIndexStatus, useMe, useStats } from '../../../api/hooks';
import type { FacetsResponse, FilterRequest } from '../../../api/types';
import { matchesMedia } from '../../../lib/motion';
import { usePhoneViewport } from '../../../hooks/usePhoneViewport';
import { AskBar } from '../AskBar/AskBar';
import { IdleView } from '../IdleView/IdleView';
import { LeavesInPlace } from './LeavesInPlace';
import { documentsAnsweredFrom, NEEDS_DETAIL, Turn, type IndexWork, type TurnState } from '../Turn/Turn';
import { datesLabel, hasActiveFilters } from '../filters';
import type { AskResponse, AskSource } from '../../../api/ask';
import type { DocumentLinkState } from '../../document/citation';
import { plural, scopeIds, turnOutcome, type AskTurn } from '../ask';
import { RETURN_TO_RESULTS, useStreamingSearch, type StreamingSearchState } from '../useStreamingSearch';
import { askPath, EMPTY_FILTERS, useSearchUrlState } from '../useSearchUrlState';
import styles from './AskScreen.module.css';

interface ThreadTurn {
  question: string;
  documentIds: number[];
  filters: FilterRequest;
  state: TurnState;
}

/**
 * What the index was doing when each answer stopped by it arrived: the work
 * finishing later does not change what the answer came during.
 */
const indexWorkWhenAnswered = new WeakMap<AskResponse, IndexWork>();

function indexWorkOf(result: AskResponse, now: IndexWork | null): IndexWork {
  const held = indexWorkWhenAnswered.get(result);
  if (held !== undefined) return held;
  if (now !== null) indexWorkWhenAnswered.set(result, now);
  return now ?? 'rebuild';
}

/** The turns to show: the finished ones, then the current one when it belongs to this question. */
function threadOf(state: StreamingSearchState, query: string, filters: FilterRequest, documentIds: number[]): ThreadTurn[] {
  // Until the run for a new question starts, the state still holds the last
  // one; it stands in as a search starting, never as a stale answer.
  if (state.query !== query || state.status === 'idle' || state.query === null) {
    return [{ question: query, documentIds, filters, state: { status: 'streaming', phaseRecords: [], activePhase: null } }];
  }
  const current: TurnState =
    state.status === 'done' && state.result !== null
      ? { status: 'done', result: state.result }
      : state.status === 'error' && state.error !== null
        ? { status: 'error', error: state.error, phaseRecords: state.phaseRecords }
        : state.status === 'stopped'
          ? { status: 'stopped', phaseRecords: state.phaseRecords }
          : { status: 'streaming', phaseRecords: state.phaseRecords, activePhase: state.activePhase, progress: state.progress };
  return [
    ...state.earlier.map((turn) => ({
      question: turn.question,
      documentIds: turn.documentIds,
      filters: turn.filters,
      state: { status: 'done', result: turn.result } as TurnState,
    })),
    { question: state.query, documentIds: state.documentIds, filters: state.filters ?? filters, state: current },
  ];
}

/** A run option for a read limit, left out when there is none. */
function readLimitOf(readLimit: number | null | undefined): { readLimit?: number } {
  return readLimit == null ? {} : { readLimit };
}

function filterLabel(filters: FilterRequest, facets: FacetsResponse | undefined): string | null {
  if (!hasActiveFilters(filters)) return null;
  const name = (list: FacetsResponse['tags'] | undefined, id: number | null | undefined): string | null =>
    id == null ? null : (list?.find((entry) => entry.id === id)?.name ?? null);
  const dates = datesLabel(filters.date_from, filters.date_to);
  const names = [
    name(facets?.correspondents, filters.correspondent_id),
    name(facets?.document_types, filters.document_type_id),
    ...filters.tag_ids.map((id) => name(facets?.tags, id)),
  ].filter((part): part is string => part !== null);
  // Dates alone read as the documents' dates, so the line is not taken for a heading or the time of asking.
  if (names.length === 0 && dates !== null) return `Dated ${dates.replace(/^since /, 'from ').replace(/^until /, 'up to ')}`;
  const parts = dates === null ? names : [...names, dates];
  return parts.length > 0 ? `Filtered by ${parts.join(' · ')}` : 'Filtered';
}

/** A short name for what a question is kept to: one document's title, or how many. */
function useScopeLabel(ids: number[], known: Map<number, string>): string | null {
  const only = ids.length === 1 ? (ids[0] ?? null) : null;
  const fetched = useDocument(only !== null && !known.has(only) ? only : null).data?.title;
  if (ids.length === 0) return null;
  if (only === null) return plural(ids.length, 'document');
  return known.get(only) ?? fetched ?? 'One document';
}

export function AskScreen(): React.ReactElement {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const navigationType = useNavigationType();
  const { query: rawQuery, filters, documentIds, aboutIds, setQuery, searchString } = useSearchUrlState();
  const query = rawQuery.trim();

  // Only Back/Forward, or a link back from a document, shows the kept answer.
  const returning = (location.state as Partial<typeof RETURN_TO_RESULTS> | null)?.returnToResults === true;
  const reuseKept = navigationType === 'POP' || returning;
  const { state, run, stop, reset, kept } = useStreamingSearch(reuseKept);

  const phone = usePhoneViewport();
  const stats = useStats().data;
  const documentCount = stats?.document_count ?? null;
  // The index is on its first read when no sync has finished and it is not being rebuilt; null until the stats are in.
  const rebuilding = useIndexStatus().data?.rebuilding != null;
  const indexWork: IndexWork | null = rebuilding
    ? 'rebuild'
    : stats === undefined
      ? null
      : stats.last_reconcile_at == null
        ? 'first-read'
        : 'update';
  const admin = useMe().data?.user?.role === 'admin';
  const facets = useFacets().data;

  const [draft, setDraft] = React.useState('');
  const fieldRef = React.useRef<HTMLInputElement>(null);
  const [slot, setSlot] = React.useState<HTMLDivElement | null>(null);

  // The scope the next question goes with; it starts as the URL's.
  const docKey = documentIds.join(',');
  const urlScope = aboutIds ?? documentIds;
  const scopeKey = urlScope.join(',');
  const [scope, setScope] = React.useState<number[]>(urlScope);
  React.useEffect(() => {
    setScope(urlScope);
    // urlScope is rebuilt from scopeKey.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scopeKey]);

  // A scope set on screen goes in the link beside the question's own, so the answer kept for that
  // question is still found on return; only the next question uses it.
  function keepScope(ids: number[]): void {
    const next = scopeIds(ids);
    setScope(next);
    setQuery(query, { documentIds, aboutIds: next, replace: true });
  }

  const filtersKey = JSON.stringify(filters);
  React.useEffect(() => {
    if (query !== '') run(query, filters, { documentIds, reuseKept });
    // filters and documentIds are rebuilt from their keys; reuseKept is read as the URL changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, filtersKey, docKey, run]);

  // A 401 means the session ended: re-resolving `me` sends the person to sign in.
  const unauthenticated = query !== '' && state.query === query && state.status === 'error' && state.error?.status === 401;
  React.useEffect(() => {
    if (unauthenticated) void queryClient.invalidateQueries({ queryKey: ME_QUERY_KEY });
  }, [unauthenticated, queryClient]);

  const idle = query === '' || unauthenticated;
  const [forgetThread, setForgetThread] = React.useState(false);
  // The home starts at its top when it takes the thread's place: the thread's scroll would carry over otherwise.
  // The thread's copy has already been pinned where it was read, so it still fades from there.
  const wasIdle = React.useRef(idle);
  React.useLayoutEffect(() => {
    if (idle && !wasIdle.current && window.scrollY !== 0) window.scrollTo({ top: 0, behavior: 'instant' });
    wasIdle.current = idle;
  }, [idle]);
  React.useEffect(() => {
    if (!idle || !forgetThread) return;
    reset();
    setForgetThread(false);
  }, [idle, forgetThread, reset]);
  // Once the screen has gone from the home to an answer or back, each view arrives in place of the other.
  const [shownIdle, setShownIdle] = React.useState(idle);
  const [switched, setSwitched] = React.useState(false);
  if (shownIdle !== idle) {
    setShownIdle(idle);
    setSwitched(true);
  }
  // A follow-up's run starts before the URL takes its question, and an answer remembered from earlier
  // in the day can finish first; until the URL catches up the thread stays whole, or the page would
  // lose its height and its scroll.
  const [following, setFollowing] = React.useState<string | null>(null);
  if (following !== null && (following === query || idle)) setFollowing(null);
  const asked = following ?? query;
  const turns = idle ? [] : threadOf(state, asked, filters, documentIds);
  const current = turns[turns.length - 1];
  const answering = current?.state.status === 'streaming';
  const waitingForIndex =
    current?.state.status === 'error'
      ? current.state.error.status === 503
      : current?.state.status === 'done' && current.state.result.no_match_reason === 'index_building';
  const retrySpent = useRetryWhenIndexReady(waitingForIndex, retry, query);

  // An answer that arrives while the screen is open is revealed; a kept one is simply there.
  const [liveQuery, setLiveQuery] = React.useState<string | null>(null);
  React.useEffect(() => {
    if (state.status === 'streaming') setLiveQuery(state.query);
  }, [state.status, state.query]);

  // Titles of every source in the thread, to name a scope without asking the server.
  const known = new Map<number, string>();
  for (const turn of turns) {
    if (turn.state.status !== 'done') continue;
    for (const source of turn.state.result.sources) {
      if (source.title !== null) known.set(source.document_id, source.title);
    }
  }
  const scopeLabel = useScopeLabel(scope, known);
  const urlScopeLabel = useScopeLabel(documentIds, known);

  function finishedTurns(): AskTurn[] {
    if (state.query !== asked || state.status !== 'done' || state.result === null) return state.earlier;
    return [
      ...state.earlier,
      { question: asked, documentIds: state.documentIds, filters: state.filters ?? filters, result: state.result },
    ];
  }

  // A pointer user keeps typing in the field; a phone puts its keyboard away for the answer.
  function keepFieldFocus(): void {
    if (matchesMedia('(pointer: coarse)')) fieldRef.current?.blur();
    else fieldRef.current?.focus({ preventScroll: true });
  }

  // Arriving to ask about a document, the field is ready for the question.
  React.useEffect(() => {
    if (query === '' && documentIds.length > 0) keepFieldFocus();
    // Only on arrival.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function ask(question: string): void {
    // A follow-up waits for the answer coming in, which would otherwise be cut off and lost.
    if (answering) return;
    setDraft('');
    const ids = scopeIds(scope);
    // Pressing New question is a fresh start even before the home has taken the thread's place.
    if (idle || forgetThread) {
      reset();
      setForgetThread(false);
      setQuery(question, { ...(idle ? {} : { filters: EMPTY_FILTERS }), documentIds: ids });
    } else {
      // Always a new turn, even for the question just asked.
      run(question, filters, { documentIds: ids, earlier: finishedTurns(), again: true });
      setFollowing(question);
      setQuery(question, { documentIds: ids, replace: true });
    }
    keepFieldFocus();
  }

  function askEverything(): void {
    setScope([]);
    run(query, EMPTY_FILTERS, { earlier: state.earlier });
    setQuery(query, { filters: EMPTY_FILTERS, documentIds: [], replace: true });
  }

  // Asked again in place of the current turn, even when it finished, reading as many documents as it was asked to.
  function retry(): void {
    run(query, filters, { documentIds, earlier: state.earlier, again: true, ...readLimitOf(state.readLimit) });
  }

  // The newest turn reads more of its documents in place, held at its height so nothing below it moves up meanwhile.
  const [heldHeight, setHeldHeight] = React.useState<number | null>(null);
  React.useEffect(() => {
    if (state.status !== 'streaming') setHeldHeight(null);
  }, [state.status]);
  function readRest(readLimit: number): void {
    if (answering) return;
    const last = threadRef.current?.lastElementChild;
    setHeldHeight(last instanceof HTMLElement ? last.getBoundingClientRect().height : null);
    run(query, filters, { documentIds, earlier: state.earlier, again: true, readLimit });
  }

  // An older turn is asked again as a new turn, as it was first asked.
  function askAgain(turn: ThreadTurn, readLimit?: number): void {
    if (answering) return;
    run(turn.question, turn.filters, { documentIds: turn.documentIds, earlier: finishedTurns(), again: true, ...readLimitOf(readLimit) });
    setFollowing(turn.question);
    setQuery(turn.question, { filters: turn.filters, documentIds: turn.documentIds, aboutIds: scopeIds(scope), replace: true });
  }

  function stopAnswering(): void {
    stop();
    // The Stop button goes, so focus returns to the field rather than the page.
    keepFieldFocus();
  }

  function newQuestion(): void {
    // The thread is forgotten once the home is shown, so until then it stays as it was read and leaves that way.
    setForgetThread(true);
    setScope([]);
    setDraft('');
    navigate('/');
    keepFieldFocus();
  }

  function askAbout(ids: number[]): void {
    keepScope(ids);
    fieldRef.current?.focus({ preventScroll: true });
  }

  function openLast(): void {
    if (kept === null || kept.query === null) return;
    navigate(askPath(kept.query, kept.filters ?? EMPTY_FILTERS, kept.documentIds), { state: RETURN_TO_RESULTS });
  }

  const openDocument = React.useCallback(
    (documentId: number, cite?: { n: number; state: DocumentLinkState }): void => {
      const params = new URLSearchParams(searchString);
      if (cite !== undefined) params.set('cite', String(cite.n));
      const search = params.toString();
      navigate(`/document/${documentId}${search === '' ? '' : `?${search}`}`, {
        state: { ...cite?.state, openedFromAnswer: true },
      });
    },
    [navigate, searchString],
  );

  function openSource(source: AskSource, n: number): void {
    openDocument(source.document_id, { n, state: { passages: source.passages ?? [] } });
  }

  // A new turn takes the top of the screen; the first one starts the page from the top.
  const turnCount = turns.length;
  const threadRef = React.useRef<HTMLDivElement>(null);
  const shownCount = React.useRef(0);
  React.useEffect(() => {
    const grew = turnCount > shownCount.current && shownCount.current > 0;
    shownCount.current = turnCount;
    if (!grew) return;
    const last = threadRef.current?.lastElementChild;
    if (last instanceof HTMLElement && typeof last.scrollIntoView === 'function') {
      last.scrollIntoView({ block: 'start', behavior: matchesMedia('(prefers-reduced-motion: reduce)') ? 'auto' : 'smooth' });
    }
  }, [turnCount]);

  const announcement =
    current?.state.status === 'done'
      ? (() => {
          const result = current.state.result;
          const outcome = turnOutcome(result);
          if (outcome === 'not_found') {
            return result.no_match_reason === 'index_building' ? 'Not searchable yet' : 'Not found in your documents';
          }
          if (outcome === 'clarify') return NEEDS_DETAIL;
          // The count the screen gives, which can name documents no source is shown for.
          const count = documentsAnsweredFrom(result);
          if (count > 0) return `Answer ready, from ${plural(count, 'document')}`;
          return outcome === 'direct' ? 'Reply ready, no documents cited' : 'Partly answered';
        })()
      : '';

  // Beside a scope chip a phone has room for only a few words.
  const scopedPlaceholder = phone
    ? scope.length === 1
      ? 'Ask about it'
      : 'Ask about them'
    : scope.length === 1
      ? 'Ask about this document'
      : 'Ask about these documents';
  const placeholder = scope.length > 0 ? scopedPlaceholder : idle ? 'Ask a question' : 'Ask a follow-up';

  return (
    <>
      {/* Holds the views, so a copy of one leaving fades over the rest and goes with the screen. */}
      <div>
        {idle ? (
          <LeavesInPlace key="idle" arrives={switched}>
            <IdleView
              onAsk={ask}
              lastQuestion={kept?.query ?? null}
              onOpenLast={openLast}
              slotRef={setSlot}
              scopeCount={scope.length}
            />
          </LeavesInPlace>
        ) : (
          <LeavesInPlace key="thread" arrives={switched}>
            <h1 className="visually-hidden">Ask</h1>
            <div ref={threadRef} className={turns.length > 1 ? styles['thread-many'] : styles['thread']}>
              {turns.map((turn, i) => {
                const isLast = i === turns.length - 1;
                const scoped = turn.documentIds.length > 0;
                const only = turn.documentIds.length === 1 ? turn.documentIds[0] : undefined;
                const named = only !== undefined ? (known.get(only) ?? (isLast ? urlScopeLabel : null)) : null;
                const context = scoped
                  ? `About ${named ?? plural(turn.documentIds.length, 'document')}`
                  : filterLabel(turn.filters, facets);
                return (
                  <Turn
                    key={i}
                    question={turn.question}
                    context={context}
                    state={turn.state}
                    last={isLast}
                    live={isLast && liveQuery === turn.question}
                    documentCount={documentCount}
                    narrowed={scoped || hasActiveFilters(turn.filters)}
                    indexWork={turn.state.status === 'done' ? indexWorkOf(turn.state.result, indexWork) : (indexWork ?? 'rebuild')}
                    asksAgain={isLast && !retrySpent}
                    admin={admin}
                    onOpenSource={openSource}
                    onOpenDocument={(id) => openDocument(id)}
                    onRetry={isLast ? retry : () => askAgain(turn)}
                    onReadRest={isLast ? readRest : (readLimit) => askAgain(turn, readLimit)}
                    holdHeight={isLast ? heldHeight : null}
                    onNewQuestion={newQuestion}
                    onAskAbout={askAbout}
                    onAskEverything={askEverything}
                  />
                );
              })}
            </div>
          </LeavesInPlace>
        )}
      </div>
      <p className="visually-hidden" aria-live="polite">
        {announcement}
      </p>
      <AskBar
        value={draft}
        onChange={setDraft}
        onSubmit={ask}
        placeholder={placeholder}
        scopeLabel={scopeLabel}
        scopeShortLabel={phone && scope.length > 1 ? `${scope.length} docs` : null}
        onClearScope={() => keepScope([])}
        waiting={answering ? 'You can ask once this answer is in.' : null}
        onStop={answering ? stopAnswering : undefined}
        anchor={idle ? slot : null}
        docked={!idle}
        inputRef={fieldRef}
      />
    </>
  );
}
