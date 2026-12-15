import React from 'react';
import { EmptyState } from '../../../components/patterns/EmptyState/EmptyState';
import { Button } from '../../../components/primitives/Button/Button';

export interface IndexNotReadyScreenProps {
  /** Called when the person asks to try again; the page re-runs its request. */
  onRetry: () => void;
  /** `h1` where the page has no heading of its own (a bare document page). */
  messageAs?: 'p' | 'h1';
}

/**
 * Shown when search, the library or a document answers 503 because the index
 * is still being built for the first time: it explains the wait.
 */
export function IndexNotReadyScreen({ onRetry, messageAs }: IndexNotReadyScreenProps): React.ReactElement {
  return (
    <EmptyState
      message="The index is initialising."
      {...(messageAs !== undefined && { messageAs })}
      description="Your documents are being read and indexed for the first time. Search is ready once that finishes; a large archive can take a few hours."
      action={
        <Button variant="secondary" onClick={onRetry}>
          Retry now
        </Button>
      }
    />
  );
}
