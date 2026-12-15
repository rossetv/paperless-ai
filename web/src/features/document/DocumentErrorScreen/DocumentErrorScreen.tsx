import React from 'react';
import { EmptyState } from '../../../components/patterns/EmptyState/EmptyState';
import { ErrorState } from '../../../components/patterns/ErrorState/ErrorState';

export type DocumentErrorScreenProps =
  | { notFound: true }
  | {
      notFound: false;
      onRetry: () => void;
      /** True while the document is being asked for again. */
      retrying: boolean;
    };

/** In place of the page when the document cannot be shown: gone from the index, or failed to load. */
export function DocumentErrorScreen(props: DocumentErrorScreenProps): React.ReactElement {
  if (props.notFound) {
    return (
      <EmptyState
        icon="document"
        messageAs="h1"
        message="Document not found"
        description="This document is no longer in the index."
      />
    );
  }
  return (
    <ErrorState
      messageAs="h1"
      message="Could not load document"
      detail="The document is unavailable right now."
      onRetry={props.onRetry}
      retrying={props.retrying}
    />
  );
}
