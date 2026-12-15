import React from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { getStats } from '../../api/client';
import { useIndexStatus } from '../../api/hooks';
import { queryKeys } from '../../api/hooks/keys';

/**
 * While `waiting` (a search is stopped by an index still being built), calls
 * `retry` once when the index status shows no sync running and the index has
 * a finished sync on record. It follows the status poll, so it never loops.
 */
export function useRetryWhenIndexReady(waiting: boolean, retry: () => void): void {
  const status = useIndexStatus().data;
  const queryClient = useQueryClient();
  const retryRef = React.useRef(retry);
  retryRef.current = retry;
  const done = React.useRef(false);

  const idle = status !== undefined && status.rebuilding == null && status.sync_progress == null;

  React.useEffect(() => {
    if (!waiting) {
      done.current = false;
      return undefined;
    }
    if (!idle || done.current) return undefined;
    let cancelled = false;
    void queryClient
      .fetchQuery({ queryKey: queryKeys.stats(), queryFn: getStats, staleTime: 0 })
      .then((stats) => {
        if (cancelled || done.current || stats.last_reconcile_at == null) return;
        done.current = true;
        retryRef.current();
      }, () => undefined);
    return () => {
      cancelled = true;
    };
  }, [waiting, idle, status, queryClient]);
}
