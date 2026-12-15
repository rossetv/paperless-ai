import React from 'react';
import { Page } from '../components/layout/Page/Page';
import { IndexScreen } from '../features/index/IndexScreen/IndexScreen';

/** The `/index` route: open to every signed-in person; the actions inside are for admins and members. */
export function IndexPage(): React.ReactElement {
  return (
    <Page>
      <IndexScreen />
    </Page>
  );
}
