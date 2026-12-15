import React, { useState } from 'react';
import { Button } from '../../../components/primitives/Button/Button';
import { Card } from '../../../components/primitives/Card/Card';
import { StatusBadge } from '../../../components/primitives/StatusBadge/StatusBadge';
import { relativeTime } from '../../../lib/relativeTime';
import type { ReconcileCycle, SyncProgress } from '../../../api/types';
import { cycleDetail, cycleOk, cycleSeconds, cycleTitle, durationText, formatWhen, progressText, rebuildRead, summaryText } from '../format';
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
        {progress === null ? 'Clearing the index' : progress.done > 0 ? progressText(progress.done, progress.total) : 'Starting'}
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

interface Row {
  cycle: ReconcileCycle;
  ok: boolean;
  when: string;
  seconds: number | null;
  detail: string;
}

/**
 * One row per cycle, newest first by the time each shows. A finished rebuild takes in the sync that
 * read the archive again: it is dated by that sync's end, carries its counts, and the sync has no row.
 */
function historyRows(cycles: readonly ReconcileCycle[]): Row[] {
  const folded = new Set<number>();
  const rows: Row[] = [];
  for (const cycle of cycles) {
    const ok = cycleOk(cycle);
    const read = cycle.kind === 'rebuild' && ok ? rebuildRead(cycle, cycles) : null;
    if (read !== null && cycleOk(read)) {
      folded.add(read.id);
      const counts = summaryText(read.summary);
      rows.push({
        cycle,
        ok,
        when: read.finished_at,
        seconds: cycleSeconds({ ...cycle, finished_at: read.finished_at }),
        detail: counts !== '' ? `Index cleared, then ${counts}` : cycleDetail(cycle),
      });
    } else {
      rows.push({ cycle, ok, when: cycle.started_at, seconds: cycleSeconds(cycle), detail: cycleDetail(cycle) });
    }
  }
  return rows
    .filter((row) => !folded.has(row.cycle.id))
    .sort((a, b) => new Date(b.when).getTime() - new Date(a.when).getTime());
}

/** The latest syncs and cleanups, newest first. A cycle that did not do its job reads as not ok. */
export function SyncHistory({ cycles: recorded, rebuilding = null, progress = null }: SyncHistoryProps): React.ReactElement {
  const [showAll, setShowAll] = useState(false);
  // A running rebuild has the one row of its own, above the rest.
  const cycles = historyRows(
    rebuilding === null ? recorded : recorded.filter((cycle) => !partOfRunningRebuild(cycle, rebuilding)),
  );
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
            {shown.map(({ cycle, ok, when, seconds, detail }) => (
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
                      detail,
                      seconds !== null && seconds > 0 ? `took ${durationText(seconds)}` : '',
                    ]
                      .filter((part) => part !== '')
                      .join(' · ')}
                  </p>
                </li>
            ))}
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
