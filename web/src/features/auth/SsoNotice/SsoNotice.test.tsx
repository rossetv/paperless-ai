import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { SsoNotice } from './SsoNotice';

describe('SsoNotice', () => {
  it('signs out of Cloudflare when this Google account has no user', async () => {
    const hrefs: string[] = [];
    const real = window.location;
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { set href(v: string) { hrefs.push(v); } },
    });
    try {
      render(<SsoNotice problem="sso_not_set_up" logoutUrl="https://team.example.com/logout" />);
      await userEvent.click(screen.getByRole('button', { name: 'Sign out' }));
      expect(hrefs).toEqual(['https://team.example.com/logout']);
    } finally {
      Object.defineProperty(window, 'location', { configurable: true, value: real });
    }
  });

  it('offers a reload when there is no Cloudflare sign-in', () => {
    render(<SsoNotice problem={undefined} logoutUrl={null} />);
    expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument();
  });

  it('explains how to make the first user when there are none', () => {
    render(<SsoNotice problem="sso_no_users" logoutUrl={null} />);
    expect(screen.getByText(/create the first admin/)).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
