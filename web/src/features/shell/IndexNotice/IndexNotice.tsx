import React from 'react';
import { Link } from 'react-router-dom';
import { useIndexStatus } from '../../../api/hooks';
import { Unauthenticated } from '../../../api/client';
import { indexHealth, waitingNotice } from '../../../api/indexStatus';
import { cn } from '../../../lib/cn';
import glass from '../../../styles/glass.module.css';
import motion from '../../../styles/motion.module.css';
import styles from './IndexNotice.module.css';

/** What is wrong with the index in a few words, or null when there is nothing to say. */
export function indexProblem(status: ReturnType<typeof useIndexStatus>): string | null {
  if (status.data !== undefined && !status.isError) {
    const health = indexHealth(status.data);
    if (health === 'down') return 'Index offline';
    if (health === 'degraded') return 'Some workers stopped';
    return waitingNotice(status.data);
  }
  // A lapsed session is handled by sign-in, not reported as an index fault.
  if (status.isError && !(status.error instanceof Unauthenticated)) return 'Index status unavailable';
  return null;
}

/** How far a running rebuild has got, as "42%", or null when it is not running or has not counted yet. */
export function rebuildProgress(status: ReturnType<typeof useIndexStatus>): string | null | undefined {
  const data = status.isError ? undefined : status.data;
  if (data?.rebuilding == null) return undefined;
  const progress = data.sync_progress;
  if (progress == null || progress.total == null || progress.total <= 0) return null;
  return `${Math.min(100, Math.floor((progress.done / progress.total) * 100))}%`;
}

/** The same state in one word, for the room left of the account button on a tablet. */
const SHORT: Record<string, string> = {
  'Index offline': 'Offline',
  'Some workers stopped': 'Some stopped',
  'Waiting for Paperless': 'Waiting',
  'Waiting for the AI provider': 'Waiting',
  'Retrying after an error': 'Retrying',
  'Index status unavailable': 'Unavailable',
};

/** The words of the pill: the full ones, and a short form shown where the full ones do not fit. */
function Words({ full, short }: { full: string; short: string }): React.ReactElement {
  return (
    <>
      <span className={styles['text']}>{full}</span>
      <span className={styles['short']} aria-hidden="true">
        {short}
      </span>
    </>
  );
}

/**
 * The index's state beside the account button. It stays out of the way while
 * the index is healthy, says calmly when it is being rebuilt and plainly when
 * something is wrong, linking to the index page.
 */
export function IndexNotice({ className }: { className?: string | undefined }): React.ReactElement {
  const status = useIndexStatus();
  const problem = indexProblem(status);
  const rebuild = rebuildProgress(status);
  // Workers waiting out a failure are not a fault: the dot takes the caution colour.
  const waiting = !status.isError && status.data !== undefined && indexHealth(status.data) === 'ok';
  const pill = cn(styles['notice'], glass['glass'], glass['regular'], motion['fade-in']);
  return (
    <div role="status" className={className}>
      {problem !== null ? (
        <Link to="/index" className={pill} title={problem}>
          <span className={cn(styles['dot'], waiting && styles['busy'])} aria-hidden="true" />
          <Words full={problem} short={SHORT[problem] ?? problem} />
        </Link>
      ) : (
        rebuild !== undefined && (
          <Link to="/index" className={pill} title={`Rebuilding index${rebuild !== null ? ` ${rebuild}` : ''}`}>
            <span className={cn(styles['dot'], styles['busy'])} aria-hidden="true" />
            <span className={styles['text']}>
              Rebuilding index{rebuild !== null && ' '}
              {rebuild !== null && <span className={styles['quiet']}>{rebuild}</span>}
            </span>
            <span className={styles['short']} aria-hidden="true">
              Rebuilding{rebuild !== null && ' '}
              {rebuild !== null && <span className={styles['quiet']}>{rebuild}</span>}
            </span>
          </Link>
        )
      )}
    </div>
  );
}
