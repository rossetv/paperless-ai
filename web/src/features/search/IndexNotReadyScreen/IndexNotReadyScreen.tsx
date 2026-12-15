import React from 'react';
import { EmptyState } from '../../../components/patterns/EmptyState/EmptyState';
import { Button } from '../../../components/primitives/Button/Button';

export interface IndexNotReadyScreenProps {
  /** Called when the person asks to try again; the page re-runs its request. */
  onRetry: () => void;
  /** `h1` where the page has no heading of its own (a bare document page). */
  messageAs?: 'p' | 'h1';
  /** What waits for the index: a search, or one document. */
  subject?: 'search' | 'document';
  /** True while the request is being made again. */
  retrying?: boolean;
  className?: string | undefined;
}

/**
 * Shown when search, the library or a document answers 503 because the index
 * is still being built for the first time: it explains the wait.
 */
export function IndexNotReadyScreen({
  onRetry,
  messageAs,
  subject = 'search',
  retrying = false,
  className,
}: IndexNotReadyScreenProps): React.ReactElement {
  const ready = subject === 'document' ? 'Documents open once that finishes' : 'Search is ready once that finishes';
  return (
    <EmptyState
      message="The index is initialising."
      {...(messageAs !== undefined && { messageAs })}
      {...(className !== undefined && { className })}
      description={`Your documents are being read and indexed for the first time. ${ready}; a large archive can take a few hours.`}
      action={
        <Button variant="secondary" onClick={onRetry} disabled={retrying} aria-busy={retrying || undefined}>
          {retrying ? 'Trying again…' : 'Retry now'}
        </Button>
      }
    />
  );
}
