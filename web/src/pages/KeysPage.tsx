import React from 'react';
import { Page } from '../components/layout/Page/Page';
import { APIKeysScreen } from '../features/access/APIKeysScreen/APIKeysScreen';

/** API keys at `/settings/keys`; admins only, gated in `routes.tsx`. */
export function KeysPage(): React.ReactElement {
  return (
    <Page>
      <APIKeysScreen />
    </Page>
  );
}
