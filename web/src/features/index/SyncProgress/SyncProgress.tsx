import React from 'react';
import { cn } from '../../../lib/cn';
import { Card } from '../../../components/primitives/Card/Card';
import motion from '../../../styles/motion.module.css';
import type { IndexStatusResponse } from '../../../api/types';
import { formatWhen, heartbeatAge } from '../format';
import { useNow } from '../useNow';
import styles from './SyncProgress.module.css';

/** A heartbeat older than this means the indexer has gone quiet mid-run. */
const QUIET_AFTER_SECONDS = 120;

export interface SyncProgressProps {
  status: IndexStatusResponse;
  /** A rebuild was asked for and the indexer has not started it yet. */
  rebuildRequested?: boolean;
  className?: string | undefined;
}

/**
 * What the indexer is doing right now: a sync or backfill with its count, or a
 * rebuild. The heartbeat line keeps counting between polls so a stuck run shows
 * as a growing gap, not a frozen number.
 */
export function SyncProgress({
  status,
  rebuildRequested = false,
  className,
}: SyncProgressProps): React.ReactElement | null {
  const rebuilding = status.rebuilding ?? null;
  const progress = status.sync_progress ?? null;
  const running = rebuilding !== null || progress !== null;
  const now = useNow(running);
  if (!running && !rebuildRequested) return null;

  const indexer = status.daemons.find((daemon) => daemon.name === 'indexer');
  const quiet =
    indexer !== undefined &&
    (indexer.state === 'stopped' ||
      (now.getTime() - new Date(indexer.last_heartbeat).getTime()) / 1000 > QUIET_AFTER_SECONDS);

  const title =
    rebuilding !== null
      ? 'Rebuilding the index'
      : progress !== null
        ? 'Syncing documents'
        : 'Rebuild requested';
  const known = progress !== null && progress.total !== null;
  const done = progress?.done ?? 0;
  const total = progress?.total ?? 0;
  const percent = known && total > 0 ? Math.min(100, Math.round((done / total) * 100)) : null;

  return (
    <section aria-labelledby="sync-progress-title" className={cn(motion['rise-in'], className)}>
      <Card className={styles['panel']}>
        <div className={styles['head']}>
          <h2 id="sync-progress-title" className={styles['title']}>
            {title}
          </h2>
          {percent !== null && <span className={styles['percent']}>{percent}%</span>}
        </div>

        {rebuilding === null && progress === null ? (
          <p className={styles['note']}>
            The indexer starts it on its next cycle. This page updates when it does.
          </p>
        ) : (
          <>
            <div
              className={cn(styles['track'], percent === null && styles['unknown'])}
              role="progressbar"
              aria-label={title}
              aria-valuemin={0}
              aria-valuemax={known ? total : undefined}
              aria-valuenow={known ? done : undefined}
              aria-valuetext={
                known
                  ? `${done.toLocaleString('en-GB')} of ${total.toLocaleString('en-GB')} documents`
                  : `${done.toLocaleString('en-GB')} documents so far`
              }
            >
              <span
                className={styles['fill']}
                style={percent === null ? undefined : { transform: `scaleX(${percent / 100})` }}
              />
            </div>
            <p className={styles['count']}>
              {known
                ? `${done.toLocaleString('en-GB')} of ${total.toLocaleString('en-GB')} documents`
                : `${done.toLocaleString('en-GB')} documents so far`}
            </p>
          </>
        )}

        {rebuilding !== null && (
          <p className={styles['note']}>
            Started {formatWhen(rebuilding)}. Search finds only the documents indexed so far until
            it finishes.
          </p>
        )}

        {indexer !== undefined && (
          <p className={cn(styles['heartbeat'], quiet && styles['quiet'])}>
            <span className={styles['pulse']} aria-hidden="true" />
            {quiet
              ? `The indexer has gone quiet. Last heard from ${heartbeatAge(indexer.last_heartbeat, now)}.`
              : `Indexer is working. Last heartbeat ${heartbeatAge(indexer.last_heartbeat, now)}.`}
          </p>
        )}
      </Card>
    </section>
  );
}
