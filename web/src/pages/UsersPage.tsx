import React from 'react';
import { Page } from '../components/layout/Page/Page';
import { UsersScreen } from '../features/access/UsersScreen/UsersScreen';

/** The people who can sign in, at `/settings/users`; admins only, gated in `routes.tsx`. */
export function UsersPage(): React.ReactElement {
  return (
    <Page>
      <UsersScreen />
    </Page>
  );
}
