/**
 * The index endpoints as the page reads them: the status with live progress and
 * rebuild state, failed documents with their reason and time, and the retry.
 * Every added field is optional, so an older server reads as "nothing running".
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { UseMutationResult, UseQueryResult } from '@tanstack/react-query';
import { BASE_URL, request } from '../../api/client';
import { queryKeys } from '../../api/hooks/keys';
import type { IndexStatusResponse } from '../../api/types';

const STATUS_POLL_MS = 5_000;
/** Polled quicker while a sync runs so the count moves. */
const STATUS_POLL_BUSY_MS = 2_000;

export interface SyncProgress {
  done: number;
  /** `null` while the run has not counted what is left. */
  total: number | null;
}

export interface IndexStatus extends IndexStatusResponse {
  /** ISO-8601 start of a running rebuild. */
  rebuilding?: string | null;
  sync_progress?: SyncProgress | null;
}

export interface FailedItem {
  document_id: number;
  title: string | null;
  failure_count: number;
  /** Admins only; `null` for anyone else and for a failure recorded before reasons were kept. */
  last_error?: string | null;
  last_attempt_at?: string | null;
  /** No longer retried on every cycle. */
  dead_lettered?: boolean;
}

export interface RetryResult {
  accepted: boolean;
  detail: string;
}

/**
 * The live index status; polled every 5 s, every 2 s while something runs or
 * `expectingWork` says something is about to, so a short run is not missed.
 */
export function useIndexLive(expectingWork = false): UseQueryResult<IndexStatus, Error> {
  return useQuery({
    queryKey: queryKeys.indexStatus(),
    queryFn: () => request<IndexStatus>(`${BASE_URL}/api/index/status`, { method: 'GET' }),
    refetchInterval: (query) => {
      const data = query.state.data;
      return expectingWork || data?.sync_progress != null || data?.rebuilding != null
        ? STATUS_POLL_BUSY_MS
        : STATUS_POLL_MS;
    },
    retry: false,
  });
}

/** The documents the indexer could not index. */
export function useFailedItems(): UseQueryResult<{ documents: FailedItem[] }, Error> {
  return useQuery({
    queryKey: queryKeys.failedDocuments(),
    queryFn: () =>
      request<{ documents: FailedItem[] }>(`${BASE_URL}/api/index/failed`, { method: 'GET' }),
    retry: false,
  });
}

/** Ask the indexer to try every failed document again (admin only). */
export function useRetryFailed(): UseMutationResult<RetryResult, Error, void> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => request<RetryResult>(`${BASE_URL}/api/index/retry`, { method: 'POST' }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.indexStatus() });
      void queryClient.invalidateQueries({ queryKey: queryKeys.failedDocuments() });
    },
  });
}
