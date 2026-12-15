import React, { useState } from 'react';
import { Button } from '../../../components/primitives/Button/Button';
import { Card } from '../../../components/primitives/Card/Card';
import { StatusBadge } from '../../../components/primitives/StatusBadge/StatusBadge';
import { relativeTime } from '../../../lib/relativeTime';
import type { ReconcileCycle, SyncProgress } from '../../../api/types';
import { cycleDetail, cycleOk, cycleSeconds, cycleTitle, formatWhen, progressText } from '../format';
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

/** The latest syncs and cleanups, newest first. A cycle that did not do its job reads as not ok. */
export function SyncHistory({ cycles, rebuilding = null, progress = null }: SyncHistoryProps): React.ReactElement {
  const [showAll, setShowAll] = useState(false);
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
              const seconds = cycleSeconds(cycle);
              return (
                <li key={cycle.id} className={styles['item']}>
                  <div className={styles['top']}>
                    <StatusBadge tone={ok ? 'ok' : 'danger'}>
                      <span className={styles['title']}>{cycleTitle(cycle)}</span>
                    </StatusBadge>
                    <time
                      className={styles['when']}
                      dateTime={cycle.started_at}
                      title={formatWhen(cycle.started_at)}
                    >
                      {relativeTime(cycle.started_at)}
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
