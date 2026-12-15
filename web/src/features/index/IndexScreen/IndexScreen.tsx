import React, { useEffect, useState } from 'react';
import { errorDetail } from '../../../api/client';
import { useIndexActivity, useReconcile, useStats } from '../../../api/hooks';
import { ErrorState } from '../../../components/patterns/ErrorState/ErrorState';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import { Toast } from '../../../components/patterns/Toast/Toast';
import { Button } from '../../../components/primitives/Button/Button';
import { PageHeader } from '../../../components/primitives/PageHeader/PageHeader';
import { useAuth } from '../../../hooks/useAuth';
import { AdminNav } from '../../shell/AdminNav/AdminNav';
import { FailedDocuments } from '../FailedDocuments/FailedDocuments';
import { useFailedItems, useIndexLive, useRetryFailed } from '../indexApi';
import { IndexOverview } from '../IndexOverview/IndexOverview';
import { RebuildControl } from '../RebuildControl/RebuildControl';
import { SyncHistory } from '../SyncHistory/SyncHistory';
import { SyncProgress } from '../SyncProgress/SyncProgress';
import styles from './IndexScreen.module.css';

type Notice = { variant: 'info' | 'error'; message: string };

/**
 * The index page: its health, what the indexer is doing now, the documents it
 * could not index, the sync history, and for an admin the rebuild.
 *
 * Only the status gates the page; the history and failed documents each fail on
 * their own. A read-only person sees everything but the actions; the reconcile
 * is for members and admins, the retry and rebuild for admins.
 */
export function IndexScreen(): React.ReactElement {
  const { role } = useAuth();
  const isAdmin = role === 'admin';
  const status = useIndexLive();
  const activity = useIndexActivity();
  const failed = useFailedItems();
  const stats = useStats();
  const reconcile = useReconcile();
  const retry = useRetryFailed();
  const [notice, setNotice] = useState<Notice | null>(null);
  const [rebuildRequested, setRebuildRequested] = useState(false);

  const rebuilding = status.data?.rebuilding != null;
  // The request is over once the indexer has picked the rebuild up.
  useEffect(() => {
    if (rebuilding) setRebuildRequested(false);
  }, [rebuilding]);

  function retryAll(): void {
    retry.mutate(undefined, {
      onSuccess: (result) => setNotice({ variant: 'info', message: result.detail }),
      onError: (error) =>
        setNotice({
          variant: 'error',
          message: errorDetail(error, 'Could not ask for a retry. Try again.'),
        }),
    });
  }

  function reconcileNow(): void {
    reconcile.mutate(undefined, {
      onSuccess: () => setNotice({ variant: 'info', message: 'Checking Paperless for changes.' }),
      onError: (error) =>
        setNotice({
          variant: 'error',
          message: errorDetail(error, 'Could not start a check. Try again.'),
        }),
    });
  }

  return (
    <div className={styles['column']}>
      <AdminNav />
      <PageHeader
        title={isAdmin ? 'Indexing' : 'Index'}
        description="How documents are picked up and made searchable."
        actions={
          role !== null && role !== 'readonly' ? (
            <Button variant="secondary" disabled={reconcile.isPending} onClick={reconcileNow}>
              {reconcile.isPending ? 'Checking…' : 'Check Paperless now'}
            </Button>
          ) : undefined
        }
      />

      {status.isLoading && <LoadingState label="Loading the index" />}

      {status.isError && status.data === undefined && (
        <ErrorState
          message="Could not load the index."
          detail="The search server may be unreachable."
          onRetry={() => void status.refetch()}
          retrying={status.isFetching}
        />
      )}

      {status.data !== undefined && (
        <div className={styles['stack']}>
          {status.isError && (
            <p className={styles['stale']} role="status">
              Could not refresh. Showing what was last received.
            </p>
          )}
          <SyncProgress status={status.data} rebuildRequested={rebuildRequested && !rebuilding} />
          <IndexOverview status={status.data} stats={stats.data} />

          {failed.isError && failed.data === undefined ? (
            <ErrorState
              message="Could not load the failed documents."
              onRetry={() => void failed.refetch()}
              retrying={failed.isFetching}
            />
          ) : (
            failed.data !== undefined && (
              <FailedDocuments
                documents={failed.data.documents}
                isAdmin={isAdmin}
                retrying={retry.isPending}
                onRetry={retryAll}
              />
            )
          )}

          {activity.isError && activity.data === undefined ? (
            <ErrorState
              message="Could not load the sync history."
              onRetry={() => void activity.refetch()}
              retrying={activity.isFetching}
            />
          ) : (
            activity.data !== undefined && <SyncHistory cycles={activity.data.cycles} />
          )}

          {isAdmin && (
            <RebuildControl
              documentCount={stats.data?.document_count}
              busy={rebuilding || rebuildRequested}
              onRequested={() => setRebuildRequested(true)}
            />
          )}
        </div>
      )}

      {notice !== null && (
        <Toast
          message={notice.message}
          variant={notice.variant}
          onDismiss={() => setNotice(null)}
          {...(notice.variant === 'info' ? { dismissAfterMs: 6000 } : {})}
        />
      )}
    </div>
  );
}
