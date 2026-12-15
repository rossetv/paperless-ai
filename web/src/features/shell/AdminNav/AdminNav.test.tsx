import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AdminNav } from './AdminNav';

vi.mock('../../../hooks/useAuth', () => ({ useAuth: vi.fn() }));
import { useAuth } from '../../../hooks/useAuth';

function renderAt(path: string, role: 'admin' | 'member'): void {
  (useAuth as ReturnType<typeof vi.fn>).mockReturnValue({ role });
  render(
    <MemoryRouter initialEntries={[path]}>
      <AdminNav />
    </MemoryRouter>,
  );
}

describe('AdminNav', () => {
  it('links every admin section and marks the one shown', () => {
    renderAt('/settings/users', 'admin');
    const links = screen.getAllByRole('link');
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      '/settings',
      '/settings/users',
      '/settings/keys',
      '/index',
      '/settings/advanced',
    ]);
    expect(screen.getByRole('link', { name: 'Users' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('link', { name: 'Connections' })).not.toHaveAttribute('aria-current');
  });

  it('marks Advanced, and not Connections, on the advanced settings', () => {
    renderAt('/settings/advanced', 'admin');
    expect(screen.getByRole('link', { name: 'Advanced' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('link', { name: 'Connections' })).not.toHaveAttribute('aria-current');
  });

  it('shows nothing to a member', () => {
    renderAt('/index', 'member');
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  });
});
