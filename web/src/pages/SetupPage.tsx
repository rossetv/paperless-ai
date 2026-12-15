import React from 'react';
import { SetupWizard } from '../features/auth/SetupWizard/SetupWizard';

/** Full-page first-run setup at `/setup`; the wizard owns its own layout. */
export function SetupPage(): React.ReactElement {
  return (
    <main>
      <SetupWizard />
    </main>
  );
}
