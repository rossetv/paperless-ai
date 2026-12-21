import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { SIGN_OUT_REQUEST } from '../../settings/signOutGuard';
import { Page } from '../../../components/layout/Page/Page';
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

function renderAt(path: string, user: object | null = USER, sso?: object): void {
  (useSetupStatus as ReturnType<typeof vi.fn>).mockReturnValue({ data: { needed: false, sso } });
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

  it('lets a keyboard user skip past the nav to the screen\'s heading', async () => {
    (useSetupStatus as ReturnType<typeof vi.fn>).mockReturnValue({ data: { needed: false } });
    (useMe as ReturnType<typeof vi.fn>).mockReturnValue({ data: { user: USER } });
    (useLogout as ReturnType<typeof vi.fn>).mockReturnValue({ mutateAsync });
    render(
      <MemoryRouter initialEntries={['/library']}>
        <AppShell>
          <main>
            <h1>Library</h1>
          </main>
        </AppShell>
      </MemoryRouter>,
    );
    await userEvent.tab();
    const skip = screen.getByRole('link', { name: 'Skip to content' });
    expect(skip).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    expect(screen.getByRole('heading', { name: 'Library' })).toHaveFocus();
  });

  it("points the skip link at the screen's main landmark", () => {
    (useSetupStatus as ReturnType<typeof vi.fn>).mockReturnValue({ data: { needed: false } });
    (useMe as ReturnType<typeof vi.fn>).mockReturnValue({ data: { user: USER } });
    (useLogout as ReturnType<typeof vi.fn>).mockReturnValue({ mutateAsync });
    render(
      <MemoryRouter initialEntries={['/library']}>
        <AppShell>
          <Page>
            <h1>Library</h1>
          </Page>
        </AppShell>
      </MemoryRouter>,
    );
    const href = screen.getByRole('link', { name: 'Skip to content' }).getAttribute('href') ?? '';
    expect(document.querySelector(href)).toBe(screen.getByRole('main'));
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

  it('lets a screen holding unsaved work stop a sign-out', async () => {
    let proceed: (() => void) | undefined;
    const hold = (event: Event): void => {
      event.preventDefault();
      proceed = (event as CustomEvent<{ proceed: () => void }>).detail.proceed;
    };
    window.addEventListener(SIGN_OUT_REQUEST, hold);
    try {
      renderAt('/settings');
      await userEvent.click(screen.getByRole('button', { name: /account menu/ }));
      await userEvent.click(screen.getByRole('menuitem', { name: 'Sign out' }));
      expect(mutateAsync).not.toHaveBeenCalled();
      expect(screen.getByText('/settings')).toBeInTheDocument();

      proceed?.();
      expect(await screen.findByText('/login')).toBeInTheDocument();
      expect(mutateAsync).toHaveBeenCalled();
    } finally {
      window.removeEventListener(SIGN_OUT_REQUEST, hold);
    }
  });

  it('opens the person\'s own account from the account menu', async () => {
    renderAt('/library');
    await userEvent.click(screen.getByRole('button', { name: /account menu/ }));
    await userEvent.click(screen.getByRole('menuitem', { name: 'Account' }));
    expect(screen.getByText('/settings/account')).toBeInTheDocument();
  });

  it('sends a single sign-on user to the Cloudflare logout, not the login page', async () => {
    const hrefs: string[] = [];
    const real = window.location;
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { set href(v: string) { hrefs.push(v); } },
    });
    try {
      mutateAsync.mockResolvedValue(undefined);
      renderAt('/library', USER, { enabled: true, logoutUrl: 'https://team.example.com/cdn-cgi/access/logout' });
      await userEvent.click(screen.getByRole('button', { name: /account menu/ }));
      await userEvent.click(screen.getByRole('menuitem', { name: 'Sign out' }));
      await waitFor(() => expect(hrefs).toEqual(['https://team.example.com/cdn-cgi/access/logout']));
      expect(screen.queryByText('/login')).not.toBeInTheDocument();
    } finally {
      Object.defineProperty(window, 'location', { configurable: true, value: real });
    }
  });
});
