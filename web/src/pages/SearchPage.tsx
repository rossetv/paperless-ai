import React from 'react';
import { Page } from '../components/layout/Page/Page';
import { AskScreen } from '../features/search/AskScreen/AskScreen';

/** `/`: ask the documents a question, then follow it up. */
export function SearchPage(): React.ReactElement {
  return (
    <Page>
      <AskScreen />
    </Page>
  );
}
