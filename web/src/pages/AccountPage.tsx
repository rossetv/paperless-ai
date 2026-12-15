import React from 'react';
import { Page } from '../components/layout/Page/Page';
import { AccountScreen } from '../features/access/AccountScreen/AccountScreen';

/** The signed-in person's own details and password, at `/settings/account`; open to every role. */
export function AccountPage(): React.ReactElement {
  return (
    <Page>
      <AccountScreen />
    </Page>
  );
}
