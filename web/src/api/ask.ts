/**
 * Ask's additions to the search wire: answer status and cited passages on the
 * result, history and a document scope on the request, and the starter
 * questions.
 */

import { useQuery, type UseQueryResult } from '@tanstack/react-query';
import { BASE_URL, request } from './client';
import type { FilterRequest, SearchRequest, SearchResponse, SourceDocument } from './types';

export type AnswerStatus = 'direct' | 'partial' | 'not_found';

/** A quote of the part of a source the answer used, with the page it came from when known. */
export interface CitedPassage {
  text: string;
  page_hint?: number | null;
}

export interface AskSource extends SourceDocument {
  /** Absent from servers that predate cited passages. */
  passages?: CitedPassage[];
}

export interface AskResponse extends SearchResponse {
  sources: AskSource[];
  /** Absent from servers that predate it, which only ever answered directly. */
  answer_status?: AnswerStatus;
  standalone_query?: string | null;
  /**
   * Typed parts of the answer (a figure, table, chart, timeline, facts). Left
   * unknown here on purpose: `readBlocks` checks every field before any is drawn.
   * Absent from servers that predate them.
   */
  blocks?: unknown[];
  /** How many documents matched and how many the answer read; null when no answer was written. */
  coverage?: AnswerCoverage | null;
  /** What is left unread of the matching documents and how to read it; null or absent when nothing is. */
  continuation?: Continuation | null;
  /** Why a partial answer is partial, in a few words from the model; null or absent otherwise. */
  status_reason?: string | null;
}

/** Why reading stopped short of every matching document. */
export type ContinuationReason = 'limit' | 'time' | 'errors' | 'quota' | 'busy';

export interface Continuation {
  /** The `read_limit` to send to read on. */
  read_limit: number;
  /** How many matching documents were not read. */
  remaining: number;
  reason: ContinuationReason;
}

export interface AnswerCoverage {
  /** Null when the matching documents could not be counted. */
  matched: number | null;
  read: number;
  basis: 'filters' | 'keywords' | 'filters_and_keywords' | 'similarity' | 'mixed' | null;
  /** For a set question, how many of the documents read are what it asks about; absent otherwise and from older servers. */
  relevant?: number | null;
  /** Of those, how many show no value that could be confirmed. */
  unconfirmed?: number | null;
  /** How many documents read were judged not to be what a set question asks about. */
  excluded?: number | null;
  /** What those were judged not to be, in a few words ("receipts"). */
  excluded_as?: string | null;
  /** How many found well outside the period a set question names were left unread. */
  outside_period?: number | null;
  /** How many more matching documents the answer saw only as a short note; absent from older servers. */
  noted?: number;
}

export interface HistoryTurn {
  question: string;
  answer: string;
}

/** The search request with a follow-up's history and a document scope. */
export interface AskRequest extends SearchRequest {
  filters: FilterRequest & { document_ids?: number[] };
  history?: HistoryTurn[];
  /** How many of the matching documents a set question reads; the server's own default when absent. */
  read_limit?: number;
}

export interface Suggestion {
  question: string;
  kind: 'correspondent' | 'document_type' | 'tag' | 'recent';
  /** The sender of the document the question is about; an older server leaves it out. */
  sender?: string | null;
  /** How many documents the named facet holds; an older server leaves it out. */
  count?: number | null;
}

export interface SuggestionsResponse {
  suggestions: Suggestion[];
}

export const SUGGESTIONS_KEY = ['search', 'suggestions'] as const;

/** GET /api/suggestions: starter questions built from the archive's own names and newest documents. */
export function useSuggestions(): UseQueryResult<SuggestionsResponse, Error> {
  return useQuery({
    queryKey: SUGGESTIONS_KEY,
    queryFn: () => request<SuggestionsResponse>(`${BASE_URL}/api/suggestions`, { method: 'GET' }),
    // They change only when the indexer runs; an older server has no such route.
    staleTime: 60_000,
    retry: false,
  });
}
