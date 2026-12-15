import React from 'react';
import { Page } from '../components/layout/Page/Page';
import { LibraryScreen } from '../features/library/LibraryScreen/LibraryScreen';

/** The `/library` route page. */
export function LibraryPage(): React.ReactElement {
  return (
    <Page>
      <LibraryScreen />
    </Page>
  );
}
