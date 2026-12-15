import React from 'react';
import { Page } from '../components/layout/Page/Page';
import { DocumentRoute } from '../features/document/DocumentRoute/DocumentRoute';
import type { DocumentParent } from '../features/document/DocumentBar/DocumentBar';
import { parentSearchOf } from '../features/document/citation';

/** The library's filters, sort and page ride along in the URL, so going back restores them. */
function parentOf(params: URLSearchParams): DocumentParent {
  return { screen: 'library', search: parentSearchOf(params) };
}

/** The `/library/document/:id` route: a document opened from the library, or by a shared link. */
export function LibraryDocumentPage(): React.ReactElement {
  return (
    <Page>
      <DocumentRoute parentOf={parentOf} />
    </Page>
  );
}
