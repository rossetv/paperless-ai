import React from 'react';
import { Link } from 'react-router-dom';
import { useIndexStatus } from '../../../api/hooks';
import { Unauthenticated } from '../../../api/client';
import { cn } from '../../../lib/cn';
import glass from '../../../styles/glass.module.css';
import motion from '../../../styles/motion.module.css';
import styles from './IndexNotice.module.css';

/** What is wrong with the index in a few words, or null when there is nothing to say. */
export function indexProblem(status: ReturnType<typeof useIndexStatus>): string | null {
  if (status.data !== undefined && !status.isError) {
    if (status.data.health === 'down') return 'Index offline';
    if (status.data.health === 'degraded') return 'Some workers stopped';
    return null;
  }
  // A lapsed session is handled by sign-in, not reported as an index fault.
  if (status.isError && !(status.error instanceof Unauthenticated)) return 'Index status unavailable';
  return null;
}

/**
 * The index's state beside the account button. It stays out of the way while
 * the index is healthy and says plainly when it is not, linking to the index page.
 */
export function IndexNotice({ className }: { className?: string | undefined }): React.ReactElement {
  const problem = indexProblem(useIndexStatus());
  return (
    <div role="status" className={className}>
      {problem !== null && (
        <Link to="/index" className={cn(styles['notice'], glass['glass'], glass['regular'], motion['fade-in'])}>
          <span className={styles['dot']} aria-hidden="true" />
          {problem}
        </Link>
      )}
    </div>
  );
}
