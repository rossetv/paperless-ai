import React from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { getStats } from '../../api/client';
import { useIndexStatus } from '../../api/hooks';
import { queryKeys } from '../../api/hooks/keys';

/**
 * While `waiting` (a search is stopped by an index still being built), calls
 * `retry` once when the index status shows no sync running and the index has
 * a finished sync on record. It follows the status poll, and retries each
 * `question` once, so a retry that fails the same way does not start another.
 * Returns whether that one retry of `question` is spent.
 */
export function useRetryWhenIndexReady(waiting: boolean, retry: () => void, question: string): boolean {
  const status = useIndexStatus().data;
  const queryClient = useQueryClient();
  const retryRef = React.useRef(retry);
  retryRef.current = retry;
  const retried = React.useRef<string | null>(null);

  const idle = status !== undefined && status.rebuilding == null && status.sync_progress == null;

  React.useEffect(() => {
    if (!waiting || !idle || retried.current === question) return undefined;
    let cancelled = false;
    void queryClient
      .fetchQuery({ queryKey: queryKeys.stats(), queryFn: getStats, staleTime: 0 })
      .then((stats) => {
        if (cancelled || retried.current === question || stats.last_reconcile_at == null) return;
        retried.current = question;
        retryRef.current();
      }, () => undefined);
    return () => {
      cancelled = true;
    };
  }, [waiting, idle, status, question, queryClient]);

  return retried.current === question;
}
