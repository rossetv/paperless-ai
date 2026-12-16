import React, { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { errorDetail } from '../../../api/client';
import { useFailedDocuments, useIndexActivity, useReconcile, useStats } from '../../../api/hooks';
import { useIndexLive, useRetryFailed } from '../../../api/indexStatus';
import { useReadiness } from '../../../api/readiness';
import type { ReconcileCycle } from '../../../api/types';
import { ErrorState } from '../../../components/patterns/ErrorState/ErrorState';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import { Toast } from '../../../components/patterns/Toast/Toast';
import { Button } from '../../../components/primitives/Button/Button';
import { PageHeader } from '../../../components/primitives/PageHeader/PageHeader';
import { useAuth } from '../../../hooks/useAuth';
import { indexProblem } from '../../shell/IndexNotice/IndexNotice';
import { SettingsFrame } from '../../shell/SettingsFrame/SettingsFrame';
import { FailedDocuments } from '../FailedDocuments/FailedDocuments';
import { IndexOverview } from '../IndexOverview/IndexOverview';
import { RebuildControl } from '../RebuildControl/RebuildControl';
import { SyncHistory } from '../SyncHistory/SyncHistory';
import { SyncProgress } from '../SyncProgress/SyncProgress';
import styles from './IndexScreen.module.css';

type Notice = { variant: 'info' | 'error'; message: string };

/** How long an asked-for rebuild holds the button when no poll ever sees it run. */
const REBUILD_WAIT_MS = 2 * 60_000;

/** How long "Check Paperless now" shows it is working: the indexer looks for the request every 5 s. */
const CHECK_WAIT_MS = 8_000;

/** What a finished check found, from the status as it stands. */
function checkResult(problem: string | null): string {
  if (problem === null) return 'Paperless is answering.';
  return problem === 'Waiting for Paperless' ? 'Paperless is still not answering.' : `${problem}.`;
}

/** The newest rebuild in the sync history; the indexer records one as a sync with `rebuilt` in its summary. */
function lastRebuildId(cycles: ReconcileCycle[] | undefined): number {
  let newest = 0;
  for (const cycle of cycles ?? []) {
    if ((cycle.summary['rebuilt'] ?? 0) > 0) newest = Math.max(newest, cycle.id);
  }
  return newest;
}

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
  const navigate = useNavigate();
  const isAdmin = role === 'admin';
  // Set while a rebuild is asked for; `after` is the newest rebuild in the history then, or
  // null when the history had not loaded, so an older rebuild cannot pass for this one.
  const [rebuildAsked, setRebuildAsked] = useState<{ after: number | null } | null>(null);
  const rebuildRequested = rebuildAsked !== null;
  const [checking, setChecking] = useState(false);
  const status = useIndexLive(rebuildRequested || checking);
  const activity = useIndexActivity();
  const failed = useFailedDocuments();
  const stats = useStats();
  const reconcile = useReconcile();
  const retry = useRetryFailed();
  // Before the secrets are saved there is nothing to read, so the actions that need it wait.
  const setupUnfinished = (useReadiness({ enabled: isAdmin }).data?.missing.length ?? 0) > 0;
  const [notice, setNotice] = useState<Notice | null>(null);

  // The stats carry the time of the last sync and are not polled, so they are read again
  // whenever the history shows a cycle they have not seen.
  const refetchStats = stats.refetch;
  const newestCycle = Math.max(0, ...(activity.data?.cycles ?? []).map((cycle) => cycle.id));
  const historyLoaded = activity.data !== undefined;
  const seenCycle = useRef<number | null>(null);
  useEffect(() => {
    if (!historyLoaded) return;
    if (seenCycle.current !== null && newestCycle !== seenCycle.current) void refetchStats();
    seenCycle.current = newestCycle;
  }, [historyLoaded, newestCycle, refetchStats]);

  // The status is polled faster than the history, so a sync it sees end reads the stats at once.
  // The indexer's own state reads "running" between cycles too, so only the progress tells.
  const working =
    status.data === undefined ? null : status.data.sync_progress != null || status.data.rebuilding != null;
  const wasWorking = useRef(false);
  useEffect(() => {
    if (working === null) return;
    if (wasWorking.current && !working) void refetchStats();
    wasWorking.current = working;
  }, [working, refetchStats]);

  // The request only asks the indexer to look: the result is said once it has had time to.
  const problemNow = indexProblem(status);
  const problemRef = useRef(problemNow);
  problemRef.current = problemNow;
  useEffect(() => {
    if (!checking) return undefined;
    const timer = setTimeout(() => {
      setChecking(false);
      setNotice({ variant: 'info', message: checkResult(problemRef.current) });
    }, CHECK_WAIT_MS);
    return () => clearTimeout(timer);
  }, [checking]);

  const rebuilding = status.data?.rebuilding != null;
  const newestRebuild = lastRebuildId(activity.data?.cycles);
  // The request is over once the indexer has picked the rebuild up, or once the
  // history shows it done, as a short one can finish between two polls.
  const rebuildSeen =
    rebuilding || (rebuildAsked?.after != null && newestRebuild > rebuildAsked.after);
  useEffect(() => {
    if (rebuildSeen) setRebuildAsked(null);
  }, [rebuildSeen]);
  // Last resort, so the button never stays disabled until a reload.
  useEffect(() => {
    if (!rebuildRequested) return undefined;
    const timer = setTimeout(() => setRebuildAsked(null), REBUILD_WAIT_MS);
    return () => clearTimeout(timer);
  }, [rebuildRequested]);

  const rebuildBusy = rebuilding || (rebuildRequested && !rebuildSeen);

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
      onSuccess: () => {
        setNotice(null);
        setChecking(true);
      },
      onError: (error) =>
        setNotice({
          variant: 'error',
          message: errorDetail(error, 'Could not start a check. Try again.'),
        }),
    });
  }

  return (
    <SettingsFrame>
      <div className={styles['column']}>
        <PageHeader
          title="Index"
          description="How documents are picked up and made searchable."
          actions={
            setupUnfinished ? (
              <Button onClick={() => void navigate('/setup')}>Finish setup</Button>
            ) : role !== null && role !== 'readonly' ? (
              <Button variant="secondary" disabled={reconcile.isPending || checking || rebuildBusy} onClick={reconcileNow}>
                {reconcile.isPending || checking ? 'Checking…' : rebuildBusy ? 'Check after the rebuild' : 'Check Paperless now'}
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
            <SyncProgress status={status.data} rebuildRequested={rebuildRequested && !rebuildSeen} />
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
                  rebuilding={rebuilding}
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
              activity.data !== undefined && (
                <SyncHistory
                  cycles={activity.data.cycles}
                  rebuilding={status.data.rebuilding}
                  progress={status.data.sync_progress}
                />
              )
            )}

            {isAdmin && !setupUnfinished && (
              <RebuildControl
                documentCount={stats.data?.document_count}
                busy={rebuildBusy}
                onRequested={() =>
                  setRebuildAsked({ after: activity.data === undefined ? null : newestRebuild })
                }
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
    </SettingsFrame>
  );
}
