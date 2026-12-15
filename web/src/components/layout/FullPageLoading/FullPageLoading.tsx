import React from 'react';
import { cn } from '../../../lib/cn';
import { Spinner } from '../../primitives/Spinner/Spinner';
import motion from '../../../styles/motion.module.css';
import styles from './FullPageLoading.module.css';

/** Full-viewport loading screen shown while bootstrap queries resolve; the spinner shows only once the wait is noticeable. */
export function FullPageLoading(): React.ReactElement {
  return (
    <div className={cn(styles['root'], motion['reveal'])}>
      <Spinner size="large" label="Loading…" />
    </div>
  );
}
