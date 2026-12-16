import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { overflowEdges, SettingsFrame } from './SettingsFrame';

vi.mock('../../../hooks/useAuth', () => ({ useAuth: vi.fn() }));
import { useAuth } from '../../../hooks/useAuth';

function renderAt(path: string, role: 'admin' | 'member'): void {
  (useAuth as ReturnType<typeof vi.fn>).mockReturnValue({ role });
  render(
    <MemoryRouter initialEntries={[path]}>
      <SettingsFrame>
        <p>Page</p>
      </SettingsFrame>
    </MemoryRouter>,
  );
}

describe('SettingsFrame', () => {
  it('lists every place and marks the one shown, the overview only on its own page', () => {
    renderAt('/settings/users', 'admin');
    const places = screen.getByRole('navigation', { name: 'Settings sections' });
    expect(within(places).getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual([
      '/settings',
      '/settings/paperless',
      '/settings/ai',
      '/settings/reading',
      '/settings/sorting',
      '/settings/search',
      '/settings/account',
      '/settings/users',
      '/settings/keys',
      '/index',
      '/settings/system',
    ]);
    expect(within(places).getByRole('link', { name: 'Users' })).toHaveAttribute('aria-current', 'page');
    expect(within(places).getByRole('link', { name: 'Overview' })).not.toHaveAttribute('aria-current');
  });

  it("marks the admin's own account page in the list", () => {
    renderAt('/settings/account', 'admin');
    const places = screen.getByRole('navigation', { name: 'Settings sections' });
    expect(within(places).getByRole('link', { name: 'Your account' })).toHaveAttribute('aria-current', 'page');
  });

  it('leads back to the list of places from a page, and not from the list itself', () => {
    renderAt('/settings/ai', 'admin');
    expect(screen.getByRole('link', { name: 'Settings' })).toHaveAttribute('href', '/settings');
  });

  it('has no way back on the list of places', () => {
    renderAt('/settings', 'admin');
    expect(screen.queryByRole('link', { name: 'Settings' })).toBeNull();
  });

  it('shows anyone but an admin the page alone', () => {
    renderAt('/index', 'member');
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Settings' })).toBeNull();
    expect(screen.getByText('Page')).toBeInTheDocument();
  });
});

describe('overflowEdges', () => {
  it('names the edges with more beyond them', () => {
    expect(overflowEdges(0, 300, 300)).toEqual({ start: false, end: false });
    expect(overflowEdges(0, 300, 500)).toEqual({ start: false, end: true });
    expect(overflowEdges(100, 300, 500)).toEqual({ start: true, end: true });
    expect(overflowEdges(200, 300, 500)).toEqual({ start: true, end: false });
  });
});
