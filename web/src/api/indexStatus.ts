/**
 * The index endpoints as the index page reads them: the status with live
 * progress, and the retry of failed documents. The status shares its cache
 * entry with `useIndexStatus`; only the polling differs.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { UseMutationResult, UseQueryResult } from '@tanstack/react-query';
import { BASE_URL, getIndexStatus, request } from './client';
import { queryKeys } from './hooks/keys';
import type { DaemonStatus, IndexHealthStatus, IndexStatusResponse, RebuildResponse } from './types';

/** Whether a worker has ever reported: the server dates one that never has to the epoch. */
export function hasReported(daemon: DaemonStatus): boolean {
  const at = new Date(daemon.last_heartbeat).getTime();
  return Number.isNaN(at) || at > 0;
}

/**
 * The index's health with the workers that have not reported yet left out: on a
 * fresh install they start after the server, and have not stopped.
 */
export function indexHealth(status: IndexStatusResponse): IndexHealthStatus {
  const reported = status.daemons.filter(hasReported);
  if (status.health === 'ok' || reported.length === 0) return status.health;
  const stopped = reported.filter((daemon) => daemon.state === 'stopped').length;
  if (stopped === 0) return 'ok';
  return stopped === reported.length ? 'down' : 'degraded';
}

/**
 * What the workers are waiting for while the index is up but not working, in a
 * few calm words, or null when none is retrying or paused. The details name
 * the service when they can; a mixed or unknown cause stays general.
 */
export function waitingNotice(status: IndexStatusResponse): string | null {
  const waiting = status.daemons.filter(
    (daemon) => hasReported(daemon) && daemon.state !== 'stopped' && daemon.waiting != null,
  );
  if (waiting.length === 0) return null;
  const causes = new Set(
    waiting.map((daemon) => {
      const detail = daemon.detail.toLowerCase();
      if (detail.includes('paperless')) return 'paperless';
      if (/provider|embedding model/.test(detail)) return 'provider';
      return 'other';
    }),
  );
  if (causes.size === 1) {
    if (causes.has('paperless')) return 'Waiting for Paperless';
    if (causes.has('provider')) return 'Waiting for the AI provider';
  }
  return 'Retrying after an error';
}

const STATUS_POLL_MS = 5_000;
/** Polled quicker while a sync runs so the count moves. */
const STATUS_POLL_BUSY_MS = 2_000;

/**
 * The live index status; polled every 5 s, every 2 s while something runs or
 * `expectingWork` says something is about to, so a short run is not missed.
 */
export function useIndexLive(expectingWork = false): UseQueryResult<IndexStatusResponse, Error> {
  return useQuery({
    queryKey: queryKeys.indexStatus(),
    queryFn: getIndexStatus,
    refetchInterval: (query) => {
      const data = query.state.data;
      return expectingWork || data?.sync_progress != null || data?.rebuilding != null
        ? STATUS_POLL_BUSY_MS
        : STATUS_POLL_MS;
    },
    retry: false,
  });
}

/** Ask the indexer to try every failed document again (admin only). */
export function useRetryFailed(): UseMutationResult<RebuildResponse, Error, void> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => request<RebuildResponse>(`${BASE_URL}/api/index/retry`, { method: 'POST' }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.indexStatus() });
      void queryClient.invalidateQueries({ queryKey: queryKeys.failedDocuments() });
    },
  });
}
