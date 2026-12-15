import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { AppShell } from './AppShell';

vi.mock('../../../api/hooks', () => ({
  useSetupStatus: vi.fn(),
  useMe: vi.fn(),
  useLogout: vi.fn(),
  useIndexStatus: () => ({ data: { health: 'ok', daemons: [] }, isError: false }),
}));
import { useLogout, useMe, useSetupStatus } from '../../../api/hooks';

const mutateAsync = vi.fn();
const USER = {
  id: 1,
  username: 'sam.rivera',
  display_name: 'Sam Rivera',
  email: 'sam@example.com',
  role: 'member' as const,
  status: 'active' as const,
  created_at: '2026-05-01T00:00:00Z',
  last_login_at: null,
};

function Where(): React.ReactElement {
  return <output>{useLocation().pathname}</output>;
}

function renderAt(path: string, user: object | null = USER): void {
  (useSetupStatus as ReturnType<typeof vi.fn>).mockReturnValue({ data: { needed: false } });
  (useMe as ReturnType<typeof vi.fn>).mockReturnValue({ data: user === null ? undefined : { user } });
  (useLogout as ReturnType<typeof vi.fn>).mockReturnValue({ mutateAsync });
  render(
    <MemoryRouter initialEntries={[path]}>
      <AppShell>
        <p>screen</p>
      </AppShell>
      <Where />
    </MemoryRouter>,
  );
}

describe('AppShell', () => {
  beforeEach(() => {
    mutateAsync.mockReset();
  });

  it('frames a signed-in screen with the wordmark, the nav and the account menu', () => {
    renderAt('/library');
    expect(screen.getByText('screen')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Paperless AI' })).toHaveAttribute('href', '/');
    expect(screen.getByRole('navigation', { name: 'Main' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /account menu/ })).toHaveTextContent('SR');
  });

  it('puts the nav and the account menu ahead of the screen in Tab order', () => {
    renderAt('/library');
    const nav = screen.getByRole('navigation', { name: 'Main' });
    const menu = screen.getByRole('button', { name: /account menu/ });
    const page = screen.getByText('screen');
    expect(nav.compareDocumentPosition(page) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(menu.compareDocumentPosition(page) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('gives sign-in only the background', () => {
    renderAt('/login');
    expect(screen.getByTestId('background')).toBeInTheDocument();
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  });

  it('shows no chrome to someone not signed in', () => {
    renderAt('/library', null);
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  });

  it('goes to sign-in after signing out, even when the sign-out request fails', async () => {
    mutateAsync.mockRejectedValue(new Error('offline'));
    renderAt('/library');
    await userEvent.click(screen.getByRole('button', { name: /account menu/ }));
    await userEvent.click(screen.getByRole('menuitem', { name: 'Sign out' }));
    expect(mutateAsync).toHaveBeenCalled();
    expect(await screen.findByText('/login')).toBeInTheDocument();
  });

});
