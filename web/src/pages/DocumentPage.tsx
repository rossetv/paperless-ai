import React from 'react';
import { Page } from '../components/layout/Page/Page';
import { DocumentRoute } from '../features/document/DocumentRoute/DocumentRoute';
import type { DocumentParent } from '../features/document/DocumentBar/DocumentBar';
import { parentSearchOf } from '../features/document/citation';

/** Opened from an answer when the URL carries its question (`?q=…`), otherwise from the library. */
function parentOf(params: URLSearchParams): DocumentParent {
  return params.has('q') ? { screen: 'search', search: parentSearchOf(params) } : { screen: 'library', search: '' };
}

/**
 * The `/document/:id` route: a document opened from an answer, or by a shared
 * link. Going back returns to the same answer without searching again.
 */
export function DocumentPage(): React.ReactElement {
  return (
    <Page>
      <DocumentRoute parentOf={parentOf} />
    </Page>
  );
}
