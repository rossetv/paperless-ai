import React from 'react';
import { cn } from '../../../lib/cn';
import { Card } from '../../../components/primitives/Card/Card';
import {
  StatusBadge,
  type StatusTone,
} from '../../../components/primitives/StatusBadge/StatusBadge';
import type { DaemonStatus, DaemonWaiting, StatsResponse } from '../../../api/types';
import type { IndexStatusResponse } from '../../../api/types';
import { hasReported, indexHealth, waitingNotice } from '../../../api/indexStatus';
import { formatWhen, heartbeatAge, plainDetail, rebuildStarting } from '../format';
import { useNow } from '../useNow';
import styles from './IndexOverview.module.css';

const WORKER_NAMES: Record<string, string> = {
  ocr: 'Text recognition',
  classifier: 'Classifier',
  indexer: 'Indexer',
  search: 'Search',
};

const WAITING_TEXT: Record<DaemonWaiting, string> = {
  retrying: 'Retrying',
  paused: 'Paused',
};

/** A worker that is up but has nothing to work with until the setup's secrets are saved. */
function waitsForSetup(daemon: DaemonStatus): boolean {
  return daemon.state !== 'stopped' && daemon.detail.trim().toLowerCase().startsWith('waiting for configuration');
}

const SETUP_WAIT = 'Waiting for setup';

/** The worker's state in one word; older servers send no `waiting`. */
function workerBadge(daemon: DaemonStatus): { tone: StatusTone; text: string } {
  if (!hasReported(daemon)) return { tone: 'neutral', text: 'Not started' };
  if (daemon.state === 'stopped') return { tone: 'danger', text: 'Stopped' };
  if (waitsForSetup(daemon)) return { tone: 'neutral', text: SETUP_WAIT };
  if (daemon.waiting != null) return { tone: 'warn', text: WAITING_TEXT[daemon.waiting] };
  return { tone: 'ok', text: daemon.state === 'idle' ? 'Idle' : 'Working' };
}

/** What the worker last said, then its heartbeat; a detail that only repeats the state is left out. */
function workerDetail(daemon: DaemonStatus, badge: string, now: Date): string {
  if (!hasReported(daemon)) return 'No heartbeat yet';
  // The server's line names the settings it lacks by their variable names.
  const detail = waitsForSetup(daemon) ? 'Starts once setup is saved' : plainDetail(daemon.detail.trim());
  const said = detail === '' || ['idle', badge.toLowerCase()].includes(detail.toLowerCase()) ? '' : `${detail} · `;
  return `${said}Heartbeat ${heartbeatAge(daemon.last_heartbeat, now)}`;
}

/** The one-word verdict of the index and the tone it is shown in. */
function verdict(status: IndexStatusResponse): { tone: StatusTone; text: string } {
  if (status.rebuilding != null) return { tone: 'warn', text: 'Rebuilding' };
  // The search server reports from the first second, so only the pipeline workers say whether indexing began.
  if (!status.daemons.some((d) => d.name !== 'search' && hasReported(d))) return { tone: 'neutral', text: 'Starting' };
  if (status.daemons.some((d) => hasReported(d) && waitsForSetup(d))) return { tone: 'neutral', text: SETUP_WAIT };
  const health = indexHealth(status);
  if (health === 'down') return { tone: 'danger', text: 'Offline' };
  if (health === 'degraded') return { tone: 'warn', text: 'Some workers have stopped' };
  const waiting = waitingNotice(status);
  if (waiting !== null) return { tone: 'warn', text: waiting };
  return { tone: 'ok', text: 'Working' };
}

function Row({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}): React.ReactElement {
  return (
    <div className={styles['row']}>
      <dt className={styles['label']}>{label}</dt>
      <dd className={styles['value']}>{children}</dd>
    </div>
  );
}

export interface IndexOverviewProps {
  status: IndexStatusResponse;
  /** From the stats endpoint; the rows that need it are left out until it arrives. */
  stats: StatsResponse | undefined;
}

/** The index's health, what it holds and when it last synced, then each worker and its heartbeat. */
export function IndexOverview({ status, stats }: IndexOverviewProps): React.ReactElement {
  const { tone, text } = verdict(status);
  const now = useNow(true, 5000);
  const lastSync = stats?.last_reconcile_at ?? null;

  return (
    <>
      <section aria-labelledby="index-overview-title" className={styles['section']}>
        <h2 id="index-overview-title" className={styles['heading']}>
          Index
        </h2>
        <Card padding="none">
          <dl className={styles['rows']}>
            <Row label="Status">
              <StatusBadge tone={tone}>{text}</StatusBadge>
            </Row>
            {stats !== undefined && (
              <Row label="Documents">
                {rebuildStarting(status) ? (
                  'Counting…'
                ) : (
                  <>
                    {stats.document_count.toLocaleString('en-GB')} indexed
                    <span className={styles['quiet']}>
                      {' '}
                      · {stats.chunk_count.toLocaleString('en-GB')} passages
                    </span>
                  </>
                )}
              </Row>
            )}
            {lastSync !== null && (
              <Row label="Last sync">
                <time dateTime={lastSync}>{formatWhen(lastSync)}</time>
              </Row>
            )}
            {stats?.embedding_model != null && (
              <Row label="Embedding model">{stats.embedding_model}</Row>
            )}
          </dl>
        </Card>
      </section>

      <section aria-labelledby="index-workers-title" className={styles['section']}>
        <h2 id="index-workers-title" className={styles['heading']}>
          Workers
        </h2>
        <Card padding="none">
          <ul className={styles['rows']}>
            {status.daemons.map((daemon) => {
              const badge = workerBadge(daemon);
              return (
                <li key={daemon.name} className={styles['row']}>
                  <span className={styles['label']}>{WORKER_NAMES[daemon.name] ?? daemon.name}</span>
                  <span className={cn(styles['value'], styles['worker'])}>
                    <StatusBadge tone={badge.tone}>{badge.text}</StatusBadge>
                    <span className={styles['quiet']}>{workerDetail(daemon, badge.text, now)}</span>
                  </span>
                </li>
              );
            })}
          </ul>
        </Card>
      </section>
    </>
  );
}
