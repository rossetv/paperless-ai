import React from 'react';
import { Page } from '../components/layout/Page/Page';
import { SettingsScreen } from '../features/settings/SettingsScreen/SettingsScreen';

/** Every settings page under `/settings`; admin-gated in `routes.tsx`. */
export function SettingsPage(): React.ReactElement {
  return (
    <Page>
      <SettingsScreen />
    </Page>
  );
}
