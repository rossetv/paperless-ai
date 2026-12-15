import React, { useState } from 'react';
import { Button } from '../../../components/primitives/Button/Button';
import { Card } from '../../../components/primitives/Card/Card';
import { StatusBadge } from '../../../components/primitives/StatusBadge/StatusBadge';
import { relativeTime } from '../../../lib/relativeTime';
import type { ReconcileCycle, SyncProgress } from '../../../api/types';
import { cycleDetail, cycleOk, cycleSeconds, cycleTitle, formatWhen, progressText, rebuildFinishedAt } from '../format';
import styles from './SyncHistory.module.css';

const FIRST_ROWS = 5;

export interface SyncHistoryProps {
  cycles: ReconcileCycle[];
  /** ISO-8601 start of a rebuild still running; it heads the list until it ends. */
  rebuilding?: string | null | undefined;
  progress?: SyncProgress | null | undefined;
}

function RunningRebuild({ started, progress }: { started: string; progress: SyncProgress | null }): React.ReactElement {
  return (
    <li className={styles['item']}>
      <div className={styles['top']}>
        <StatusBadge tone="warn">
          <span className={styles['title']}>Rebuild running</span>
        </StatusBadge>
        <time className={styles['when']} dateTime={started} title={formatWhen(started)}>
          {relativeTime(started)}
        </time>
      </div>
      <p className={styles['detail']}>
        {progress !== null ? progressText(progress.done, progress.total) : 'Clearing the index'}
      </p>
    </li>
  );
}

/**
 * Whether the cycle is the wipe that opened the rebuild still running. The indexer records it as
 * soon as the index is cleared, so it ends after the rebuild's start; an earlier rebuild ended before.
 */
function partOfRunningRebuild(cycle: ReconcileCycle, rebuilding: string): boolean {
  return cycle.kind === 'rebuild' && new Date(cycle.finished_at).getTime() >= new Date(rebuilding).getTime();
}

/** The latest syncs and cleanups, newest first. A cycle that did not do its job reads as not ok. */
export function SyncHistory({ cycles: recorded, rebuilding = null, progress = null }: SyncHistoryProps): React.ReactElement {
  const [showAll, setShowAll] = useState(false);
  // A running rebuild has the one row of its own, above the rest.
  const cycles = rebuilding === null ? recorded : recorded.filter((cycle) => !partOfRunningRebuild(cycle, rebuilding));
  const shown = showAll ? cycles : cycles.slice(0, FIRST_ROWS);

  return (
    <section aria-labelledby="history-title" className={styles['section']}>
      <h2 id="history-title" className={styles['heading']}>
        Sync history
      </h2>
      {cycles.length === 0 && rebuilding === null ? (
        <p className={styles['empty']}>No syncs yet.</p>
      ) : (
        <Card padding="none">
          <ol className={styles['list']}>
            {rebuilding !== null && <RunningRebuild started={rebuilding} progress={progress} />}
            {shown.map((cycle) => {
              const ok = cycleOk(cycle);
              // A finished rebuild is dated, and timed, by when it ended, not by when the index was cleared.
              const when = cycle.kind === 'rebuild' && ok ? rebuildFinishedAt(cycle, recorded) : cycle.started_at;
              const seconds = cycleSeconds(when === cycle.started_at ? cycle : { ...cycle, finished_at: when });
              return (
                <li key={cycle.id} className={styles['item']}>
                  <div className={styles['top']}>
                    <StatusBadge tone={ok ? 'ok' : 'danger'}>
                      <span className={styles['title']}>{cycleTitle(cycle)}</span>
                    </StatusBadge>
                    <time
                      className={styles['when']}
                      dateTime={when}
                      title={formatWhen(when)}
                    >
                      {relativeTime(when)}
                    </time>
                  </div>
                  <p className={styles['detail']}>
                    {[
                      cycleDetail(cycle),
                      seconds !== null && seconds > 0 ? `took ${seconds} s` : '',
                    ]
                      .filter((part) => part !== '')
                      .join(' · ')}
                  </p>
                </li>
              );
            })}
          </ol>
          {cycles.length > FIRST_ROWS && (
            <div className={styles['foot']}>
              <Button variant="ghost" size="small" onClick={() => setShowAll(!showAll)}>
                {showAll ? 'Show fewer' : `Show all ${cycles.length}`}
              </Button>
            </div>
          )}
        </Card>
      )}
    </section>
  );
}
