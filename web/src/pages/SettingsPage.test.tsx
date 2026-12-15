import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { SettingsPage } from './SettingsPage';

vi.mock('../features/settings/SettingsScreen/SettingsScreen', () => ({
  SettingsScreen: () => <div data-testid="settings-screen" />,
}));

describe('SettingsPage', () => {
  it('renders the settings screen in the page landmark', () => {
    render(
      <MemoryRouter>
        <SettingsPage />
      </MemoryRouter>,
    );
    expect(screen.getByRole('main')).toContainElement(screen.getByTestId('settings-screen'));
  });
});
