import React from 'react';
import { EmptyState } from '../../../components/patterns/EmptyState/EmptyState';
import { ErrorState } from '../../../components/patterns/ErrorState/ErrorState';

export interface DocumentErrorScreenProps {
  /** True for a 404; false shows a generic load-failure message. */
  notFound: boolean;
}

/** In place of the page when the document cannot be shown: gone from the index, or failed to load. */
export function DocumentErrorScreen({ notFound }: DocumentErrorScreenProps): React.ReactElement {
  if (notFound) {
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
      detail="The document is unavailable. Try again in a moment."
    />
  );
}
