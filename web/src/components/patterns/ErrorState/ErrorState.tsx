import React from 'react';
import { Button } from '../../primitives/Button/Button';
import { cn } from '../../../lib/cn';
import styles from '../EmptyState/EmptyState.module.css';
import own from './ErrorState.module.css';

export interface ErrorStateProps {
  /** What failed, in plain words: "Could not load the library." */
  message: string;
  /** The reason, when the server gave one. */
  detail?: string | undefined;
  /** Shows a retry button that calls this. */
  onRetry?: (() => void) | undefined;
  /** While a retry runs the button says so and cannot be pressed twice. */
  retrying?: boolean;
  /** Defaults to "Try again". */
  retryLabel?: string;
  /** A heading when the error is the page's main content. */
  messageAs?: 'p' | 'h1';
  className?: string | undefined;
}

/** A failure in place of content: what went wrong, why if known, and a retry. Announced when it appears. */
export function ErrorState({
  message,
  detail,
  onRetry,
  retrying = false,
  retryLabel = 'Try again',
  messageAs: Message = 'p',
  className,
}: ErrorStateProps): React.ReactElement {
  return (
    <div className={cn(styles['empty-state'], className)} role="alert">
      <Message className={cn(styles['message'], own['message'], Message === 'h1' && styles['message-heading'])}>
        <span className={own['dot']} aria-hidden="true" />
        {message}
      </Message>
      {detail !== undefined && detail !== '' && <p className={styles['description']}>{detail}</p>}
      {onRetry !== undefined && (
        <div className={styles['action']}>
          <Button variant="secondary" onClick={onRetry} disabled={retrying} aria-busy={retrying || undefined}>
            {retrying ? 'Trying again…' : retryLabel}
          </Button>
        </div>
      )}
    </div>
  );
}
