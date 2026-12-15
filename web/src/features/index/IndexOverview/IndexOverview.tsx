import React from 'react';
import { Card } from '../../../components/primitives/Card/Card';
import {
  StatusBadge,
  type StatusTone,
} from '../../../components/primitives/StatusBadge/StatusBadge';
import type { DaemonStatus, StatsResponse } from '../../../api/types';
import type { IndexStatus } from '../indexApi';
import { formatWhen, heartbeatAge } from '../format';
import { useNow } from '../useNow';
import styles from './IndexOverview.module.css';

const WORKER_NAMES: Record<string, string> = {
  ocr: 'Text recognition',
  classifier: 'Classifier',
  indexer: 'Indexer',
  search: 'Search',
};

const WORKER_TONES: Record<DaemonStatus['state'], StatusTone> = {
  running: 'ok',
  idle: 'ok',
  stopped: 'danger',
};

/** The one-word verdict of the index and the tone it is shown in. */
function verdict(status: IndexStatus): { tone: StatusTone; text: string } {
  if (status.rebuilding != null) return { tone: 'warn', text: 'Rebuilding' };
  if (status.health === 'down') return { tone: 'danger', text: 'Offline' };
  if (status.health === 'degraded') return { tone: 'warn', text: 'Some workers have stopped' };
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
  status: IndexStatus;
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
                {stats.document_count.toLocaleString('en-GB')} indexed
                <span className={styles['quiet']}>
                  {' '}
                  · {stats.chunk_count.toLocaleString('en-GB')} passages
                </span>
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
            {status.daemons.map((daemon) => (
              <li key={daemon.name} className={styles['row']}>
                <span className={styles['label']}>{WORKER_NAMES[daemon.name] ?? daemon.name}</span>
                <span className={styles['value']}>
                  <StatusBadge tone={WORKER_TONES[daemon.state]}>
                    {daemon.state === 'stopped' ? 'Stopped' : daemon.detail || 'Working'}
                  </StatusBadge>
                  <span className={styles['quiet']}>
                    Heartbeat {heartbeatAge(daemon.last_heartbeat, now)}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        </Card>
      </section>
    </>
  );
}
