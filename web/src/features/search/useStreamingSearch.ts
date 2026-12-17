/**
 * Drives the `POST /api/search/stream` NDJSON stream into UI state.
 *
 * A non-OK initial response is recorded with its HTTP status so `SearchPage`
 * can route it: 401 to login, 503 to "index not ready", anything else to the
 * error screen. Each run aborts the previous one, and frames from a superseded
 * run are dropped so a slow earlier stream never overwrites a newer one.
 */

import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ApiError,
  parseNdjson,
  streamSearch,
  Unauthenticated,
} from '../../api/client';
import { queryKeys } from '../../api/hooks/keys';
import type {
  FilterRequest,
  MeResponse,
  PhaseProgress,
  PhaseRecord,
  SearchPhase,
} from '../../api/types';
import type { AskResponse } from '../../api/ask';
import { buildAskRequest, conversationIdOf, historyOf, scopeIds, type AskTurn } from './ask';

export type StreamStatus = 'idle' | 'streaming' | 'done' | 'error' | 'stopped';

export interface StreamFailure {
  /** HTTP status of a failed initial response; absent for in-stream errors. */
  status?: number;
  /** The kind of an in-stream error frame, e.g. `provider` when the AI account is out of credit. */
  kind?: string;
  /** Why an AI call failed, from a `model` error frame or a 502 body; any value, as the server sent it. */
  reason?: string;
  message: string;
}

export interface StreamingSearchState {
  status: StreamStatus;
  /**
   * The query this state belongs to, so the page never flashes a superseded
   * query's answer for a new one.
   */
  query: string | null;
  /** The filters and document scope the query ran with. */
  filters: FilterRequest | null;
  documentIds: number[];
  /** How many matching documents the question was asked to read; null for the server's own number. */
  readLimit: number | null;
  /** The finished turns of the thread before this one, oldest first. */
  earlier: AskTurn[];
  /** Completed phases, in order. */
  phaseRecords: PhaseRecord[];
  activePhase: SearchPhase | null;
  /** How far the latest long phase has got; null until one reports. */
  progress: PhaseProgress | null;
  result: AskResponse | null;
  error: StreamFailure | null;
}

const INITIAL_STATE: StreamingSearchState = {
  status: 'idle',
  query: null,
  filters: null,
  documentIds: [],
  readLimit: null,
  earlier: [],
  phaseRecords: [],
  activePhase: null,
  progress: null,
  result: null,
  error: null,
};

type Action =
  | { type: 'start'; query: string; filters: FilterRequest; documentIds: number[]; readLimit: number | null; earlier: AskTurn[] }
  | { type: 'phaseStart'; phase: SearchPhase }
  | { type: 'progress'; progress: PhaseProgress }
  | { type: 'phaseDone'; record: PhaseRecord }
  | { type: 'result'; result: AskResponse }
  | { type: 'error'; error: StreamFailure }
  | { type: 'stopped' }
  | { type: 'replace'; state: StreamingSearchState };

function reducer(
  state: StreamingSearchState,
  action: Action,
): StreamingSearchState {
  switch (action.type) {
    case 'start':
      return {
        status: 'streaming',
        query: action.query,
        filters: action.filters,
        documentIds: action.documentIds,
        readLimit: action.readLimit,
        earlier: action.earlier,
        phaseRecords: [],
        activePhase: null,
        progress: null,
        result: null,
        error: null,
      };
    case 'phaseStart':
      return { ...state, activePhase: action.phase };
    case 'progress':
      return { ...state, progress: action.progress };
    case 'phaseDone':
      // Clear the active phase so a finished row never shows "in progress" in
      // the gap before the next phase_start.
      return {
        ...state,
        activePhase: null,
        phaseRecords: [...state.phaseRecords, action.record],
      };
    case 'result':
      return {
        ...state,
        status: 'done',
        activePhase: null,
        result: action.result,
      };
    case 'error':
      return {
        ...state,
        status: 'error',
        activePhase: null,
        error: action.error,
      };
    case 'stopped':
      return { ...state, status: 'stopped', activePhase: null };
    case 'replace':
      return action.state;
    default:
      return state;
  }
}

/**
 * How long a stream may go without a frame before it counts as lost: longer
 * than one model call is allowed to take, so only a hung stream reaches it.
 */
export const STREAM_IDLE_LIMIT_MS = 240_000;

const STALLED = 'The answer stopped coming. Try again.';

const UNAVAILABLE = 'The search is unavailable right now. Try again in a moment.';

/** The request itself failed to reach the server; set apart from errors thrown later. */
class RequestNotSent extends Error {}

function toFailure(err: unknown): StreamFailure {
  if (err instanceof Unauthenticated) {
    return { status: 401, message: err.message };
  }
  if (err instanceof ApiError) {
    // Without a server detail, a 5xx or a non-JSON 2xx has only generic text.
    const generic = err.detail === undefined && (err.status >= 500 || err.status < 400);
    return {
      status: err.status,
      ...(err.reason !== undefined ? { reason: err.reason } : {}),
      message: generic ? UNAVAILABLE : err.message,
    };
  }
  if (err instanceof RequestNotSent) {
    return { message: UNAVAILABLE };
  }
  return {
    message: err instanceof Error ? err.message : 'The search failed.',
  };
}

/**
 * The last finished search, kept in the query cache so Back from a preview shows
 * the answer again instead of paying for the same search twice. Sign-out clears
 * the cache, and the entry also names its user, so another user never sees it.
 */
const KEPT_QUERY_KEY = ['search', 'kept'] as const;

interface KeptSearch {
  userId: number;
  key: string;
  state: StreamingSearchState;
}

const searchKey = (query: string, filters: FilterRequest, documentIds: number[], readLimit: number | null): string =>
  `${query}\u0000${JSON.stringify(filters)}\u0000${documentIds.join(',')}\u0000${readLimit ?? ''}`;

/** Router location state of a link back to the results, which shows the kept answer like Back. */
export const RETURN_TO_RESULTS = { returnToResults: true } as const;

export interface RunOptions {
  /** Keeps the question to these documents. */
  documentIds?: number[];
  /** The thread so far: a follow-up is read against its last turns. */
  earlier?: AskTurn[];
  /** Shows the signed-in user's kept search instead, when it is this same search. */
  reuseKept?: boolean;
  /** Runs even when this same search is the current one, as a question asked again. */
  again?: boolean;
  /** Reads this many of a set question's matching documents, as when reading the rest of them. */
  readLimit?: number;
}

export interface UseStreamingSearch {
  state: StreamingSearchState;
  /**
   * Starts a search, cancelling any in-flight one. The same search already
   * running or finished is left alone, unless `again` is set; a failed one runs again.
   */
  run: (query: string, filters: FilterRequest, options?: RunOptions) => void;
  /** Ends the answer coming in; the turn shows as stopped and can be asked again. */
  stop: () => void;
  /** Cancels any search and forgets the thread, for a new question. The kept search stays. */
  reset: () => void;
  /** Cancels any search and shows these finished turns as the thread, as a stored conversation is reopened. */
  open: (turns: AskTurn[]) => void;
  /** The signed-in user's last finished search, which Back or a link back shows again; null when none. */
  kept: StreamingSearchState | null;
}

/**
 * Runs agentic searches as a live NDJSON stream. With `restore` (read on the
 * first render only), the signed-in user's last finished search is shown again
 * without searching, as when the page is reached by Back.
 */
export function useStreamingSearch(restore = false): UseStreamingSearch {
  const queryClient = useQueryClient();
  const currentUserId = (): number | undefined =>
    queryClient.getQueryData<MeResponse>(queryKeys.me())?.user.id;

  const [restored] = useState<KeptSearch | undefined>(() => {
    const entry = queryClient.getQueryData<KeptSearch>(KEPT_QUERY_KEY);
    return restore && entry?.userId === currentUserId() ? entry : undefined;
  });
  // Observing the entry while the page is mounted makes its garbage-collection
  // delay run from leaving the page rather than from when the answer finished.
  const keptEntry = useQuery({
    queryKey: KEPT_QUERY_KEY,
    queryFn: (): Promise<KeptSearch> => Promise.reject(new Error('The kept search is only ever set.')),
    enabled: false,
  }).data;
  const [state, dispatch] = useReducer(
    reducer,
    restored?.state ?? INITIAL_STATE,
  );

  // Refs, not state: changing them must not re-render, and the async loop
  // must read the latest value.
  const controllerRef = useRef<AbortController | null>(null);
  const runIdRef = useRef(0);
  const stateRef = useRef(state);
  stateRef.current = state;
  const keyRef = useRef<string | null>(restored?.key ?? null);

  useEffect(() => {
    const userId = currentUserId();
    // An answer given while the index was filling is not one to come back to.
    const searchable = state.result?.no_match_reason !== 'index_building';
    if (state.status === 'done' && searchable && keyRef.current !== null && userId !== undefined) {
      queryClient.setQueryData<KeptSearch>(KEPT_QUERY_KEY, {
        userId,
        key: keyRef.current,
        state,
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state, queryClient]);

  const run = useCallback((query: string, filters: FilterRequest, options: RunOptions = {}): void => {
    const documentIds = scopeIds(options.documentIds ?? []);
    const earlier = options.earlier ?? [];
    const readLimit = options.readLimit ?? null;
    const key = searchKey(query, filters, documentIds, readLimit);
    const status = stateRef.current.status;
    // A run that names no read limit, as from the link, is the search already shown however far it read.
    const shown = options.readLimit === undefined ? searchKey(query, filters, documentIds, stateRef.current.readLimit) : key;
    if (options.again !== true && keyRef.current === shown && (status === 'done' || status === 'streaming')) {
      return;
    }
    if (options.reuseKept === true) {
      const entry = queryClient.getQueryData<KeptSearch>(KEPT_QUERY_KEY);
      // The link holds no read limit, so going back to a question shows it however much of it was read.
      const wanted = options.readLimit === undefined && entry !== undefined ? searchKey(query, filters, documentIds, entry.state.readLimit ?? null) : key;
      if (entry !== undefined && entry.key === wanted && entry.userId === currentUserId()) {
        controllerRef.current?.abort();
        runIdRef.current += 1;
        keyRef.current = entry.key;
        dispatch({ type: 'replace', state: entry.state });
        return;
      }
    }
    keyRef.current = key;
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    const runId = runIdRef.current + 1;
    runIdRef.current = runId;

    const isCurrent = (): boolean =>
      runId === runIdRef.current && !controller.signal.aborted;

    dispatch({ type: 'start', query, filters, documentIds, readLimit, earlier });

    let quiet: number | undefined;
    const heard = (): void => {
      window.clearTimeout(quiet);
      quiet = window.setTimeout(() => {
        if (!isCurrent()) return;
        controller.abort();
        dispatch({ type: 'error', error: { message: STALLED } });
      }, STREAM_IDLE_LIMIT_MS);
    };
    controller.signal.addEventListener('abort', () => window.clearTimeout(quiet));
    heard();

    void (async () => {
      try {
        // fetch rejects with a TypeError when the network fails.
        const response = await streamSearch(
          buildAskRequest(query, filters, documentIds, historyOf(earlier), readLimit ?? undefined, conversationIdOf(earlier)),
          controller.signal,
        ).catch((err: unknown) => {
          throw err instanceof TypeError ? new RequestNotSent() : err;
        });
        if (!isCurrent()) {
          return;
        }
        for await (const event of parseNdjson(response.body)) {
          if (!isCurrent()) {
            return;
          }
          heard();
          switch (event.type) {
            case 'phase_start':
              dispatch({ type: 'phaseStart', phase: event.phase });
              break;
            case 'phase_done':
              // Drop the frame envelope (type, seq).
              dispatch({
                type: 'phaseDone',
                record: {
                  phase: event.phase,
                  label: event.label,
                  detail: event.detail ?? {},
                  tokens: event.tokens ?? null,
                  cost: event.cost ?? null,
                  ms: event.ms ?? 0,
                },
              });
              break;
            case 'phase_progress':
              dispatch({ type: 'progress', progress: { phase: event.phase, done: event.done, total: event.total } });
              break;
            case 'result':
              dispatch({ type: 'result', result: event.result as AskResponse });
              // The server records the search and its conversation; refresh the lists that show them.
              void queryClient.invalidateQueries({
                queryKey: queryKeys.recentSearches(),
              });
              void queryClient.invalidateQueries({ queryKey: queryKeys.conversationLists() });
              return;
            case 'error':
              dispatch({
                type: 'error',
                error: {
                  // Same state as a 503 on the initial response.
                  ...(event.kind === 'index_not_ready' ? { status: 503 } : {}),
                  kind: event.kind,
                  ...(typeof event.reason === 'string' ? { reason: event.reason } : {}),
                  message: event.message,
                },
              });
              return;
            default:
              break;
          }
        }
        if (isCurrent()) {
          dispatch({
            type: 'error',
            error: { message: 'The search ended unexpectedly.' },
          });
        }
      } catch (err) {
        // A deliberate abort (supersede / unmount) is not a user-facing error.
        if (!isCurrent()) {
          return;
        }
        if (err instanceof DOMException && err.name === 'AbortError') {
          return;
        }
        dispatch({ type: 'error', error: toFailure(err) });
      } finally {
        window.clearTimeout(quiet);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queryClient]);

  const stop = useCallback((): void => {
    if (stateRef.current.status !== 'streaming') return;
    controllerRef.current?.abort();
    runIdRef.current += 1;
    dispatch({ type: 'stopped' });
  }, []);

  const reset = useCallback((): void => {
    controllerRef.current?.abort();
    runIdRef.current += 1;
    keyRef.current = null;
    dispatch({ type: 'replace', state: INITIAL_STATE });
  }, []);

  const open = useCallback((turns: AskTurn[]): void => {
    const last = turns[turns.length - 1];
    if (last === undefined) return;
    controllerRef.current?.abort();
    runIdRef.current += 1;
    keyRef.current = searchKey(last.question, last.filters, last.documentIds, null);
    dispatch({
      type: 'replace',
      state: {
        ...INITIAL_STATE,
        status: 'done',
        query: last.question,
        filters: last.filters,
        documentIds: last.documentIds,
        earlier: turns.slice(0, -1),
        result: last.result,
      },
    });
  }, []);

  // Abort on unmount so a late frame can't dispatch and the request is released.
  useEffect(() => {
    return () => {
      controllerRef.current?.abort();
    };
  }, []);

  const kept = keptEntry !== undefined && keptEntry.userId === currentUserId() ? keptEntry.state : null;
  return { state, run, stop, reset, open, kept };
}
