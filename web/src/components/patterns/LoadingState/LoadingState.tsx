import React from 'react';
import { Spinner } from '../../primitives/Spinner/Spinner';
import { cn } from '../../../lib/cn';
import motion from '../../../styles/motion.module.css';
import styles from './LoadingState.module.css';

export interface LoadingStateProps {
  /** What is loading, said to screen readers and shown beside the spinner: "Loading documents". */
  label: string;
  /** inline sits in a row; block takes the content's place in the column. Defaults to block. */
  layout?: 'inline' | 'block';
  className?: string | undefined;
}

/**
 * A wait in place of content. It fades in only after a short delay, so a fast
 * load shows nothing at all; screen readers hear the label at once.
 */
export function LoadingState({ label, layout = 'block', className }: LoadingStateProps): React.ReactElement {
  return (
    <div className={cn(styles['loading'], styles[layout], className)} role="status">
      <span className={cn(styles['visible'], motion['reveal'])} aria-hidden="true">
        <Spinner size="small" label={label} />
        <span>{label}</span>
      </span>
      <span className="visually-hidden">{label}</span>
    </div>
  );
}
