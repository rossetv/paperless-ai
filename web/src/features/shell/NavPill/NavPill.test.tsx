import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { NavPill } from './NavPill';

function Where(): React.ReactElement {
  const { pathname, search, key } = useLocation();
  return <output data-key={key}>{pathname + search}</output>;
}

function renderAt(path: string, isAdmin: boolean): void {
  render(
    <MemoryRouter initialEntries={[path]}>
      <NavPill isAdmin={isAdmin} />
      <Where />
    </MemoryRouter>,
  );
}

describe('NavPill', () => {
  it('offers an admin Ask, Library and Settings', () => {
    renderAt('/', true);
    const nav = screen.getByRole('navigation', { name: 'Main' });
    expect(nav).toHaveTextContent('AskLibrarySettings');
    expect(screen.getByRole('link', { name: 'Settings' })).toHaveAttribute('href', '/settings');
  });

  it('offers anyone else the index in place of Settings', () => {
    renderAt('/', false);
    expect(screen.queryByRole('link', { name: 'Settings' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Index' })).toHaveAttribute('href', '/index');
  });

  it('marks Ask as the current tab while reading a document from an answer', () => {
    renderAt('/document/12?q=rent', true);
    expect(screen.getByRole('link', { name: 'Ask' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('link', { name: 'Library' })).not.toHaveAttribute('aria-current');
  });

  it('marks Settings as current on the index page for an admin', () => {
    renderAt('/index', true);
    expect(screen.getByRole('link', { name: 'Settings' })).toHaveAttribute('aria-current', 'page');
  });

  it('takes Ask back to an empty question from an answer', async () => {
    renderAt('/?q=rent', true);
    await userEvent.click(screen.getByRole('link', { name: 'Ask' }));
    expect(screen.getByRole('status')).toHaveTextContent(/^\/$/);
  });

  it('scrolls the current page to its top instead of reloading it', async () => {
    window.scrollTo = vi.fn();
    renderAt('/library', true);
    const before = screen.getByRole('status').getAttribute('data-key');
    await userEvent.click(screen.getByRole('link', { name: 'Library' }));
    expect(screen.getByRole('status').getAttribute('data-key')).toBe(before);
    expect(window.scrollTo).toHaveBeenCalledWith(expect.objectContaining({ top: 0 }));
  });
});
