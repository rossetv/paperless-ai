import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ADMIN, fakeApi, renderScreen, user } from '../testApi';
import type { FakeApi } from '../testApi';
import { AccountScreen } from './AccountScreen';

function setup(extra: Parameters<typeof fakeApi>[0] = {}, me = ADMIN): FakeApi {
  const api = fakeApi({ 'GET /api/auth/me': { json: { user: me } }, ...extra });
  renderScreen(<AccountScreen />);
  return api;
}

afterEach(() => vi.unstubAllGlobals());

describe('Where it sits', () => {
  it('gives an admin the Settings places beside it and a way back to Settings', async () => {
    setup();
    expect(await screen.findByRole('navigation', { name: 'Settings sections' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Settings' })).toHaveAttribute('href', '/settings');
  });

  it('gives anyone else the page alone', async () => {
    setup({}, user({ role: 'member' }));
    expect(await screen.findByLabelText('Name')).toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'Settings sections' })).not.toBeInTheDocument();
  });
});

describe('Your details', () => {
  it('hides the email under single sign-on, where it is what signs you in', async () => {
    setup({ 'GET /api/setup/status': { json: { needed: false, sso: { enabled: true, logoutUrl: null } } } });
    expect(await screen.findByLabelText('Name')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByLabelText('Email')).not.toBeInTheDocument());
  });

  it('shows who you are and cannot save until something changes', async () => {
    setup();
    expect(await screen.findByLabelText('Name')).toHaveValue('Alex Morgan');
    expect(screen.getByText('alex.morgan · Admin')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('sends only the name when only the name changed, and says it was saved', async () => {
    const changed = { ...ADMIN, display_name: 'Alex M' };
    const api = setup({ 'PATCH /api/auth/me': { json: { user: changed } } });
    const name = await screen.findByLabelText('Name');
    await userEvent.clear(name);
    await userEvent.type(name, 'Alex M');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(api.lastBody('PATCH /api/auth/me')).toEqual({ display_name: 'Alex M' });
    // The saved value is now the baseline: nothing left to save.
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('removes the email by sending an empty one', async () => {
    const api = setup({ 'PATCH /api/auth/me': { json: { user: { ...ADMIN, email: null } } } });
    await userEvent.clear(await screen.findByLabelText('Email'));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.lastBody('PATCH /api/auth/me')).toEqual({ email: '' }));
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
  });

  it('refuses an email that is not one before asking the server', async () => {
    const api = setup();
    const email = await screen.findByLabelText('Email');
    await userEvent.clear(email);
    await userEvent.type(email, 'nope');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Enter an email like name@example.com.')).toBeInTheDocument();
    expect(api.count('PATCH /api/auth/me')).toBe(0);
  });

  it('is open to a member as much as to an admin', async () => {
    setup({}, user({ id: 5, username: 'jo.patel', display_name: 'Jo Patel' }));
    expect(await screen.findByText('jo.patel · Member')).toBeInTheDocument();
  });
});

describe('Password', () => {
  async function fill(current: string, next: string, confirm: string): Promise<void> {
    const currentField = await screen.findByLabelText('Current password');
    if (current !== '') await userEvent.type(currentField, current);
    await userEvent.type(screen.getByLabelText('New password'), next);
    await userEvent.type(screen.getByLabelText('Confirm new password'), confirm);
    await userEvent.click(screen.getByRole('button', { name: 'Change password' }));
  }

  it('keeps Change password off until every field is filled', async () => {
    setup();
    const change = await screen.findByRole('button', { name: 'Change password' });
    expect(change).toBeDisabled();
    await userEvent.type(screen.getByLabelText('Current password'), 'the old one');
    await userEvent.type(screen.getByLabelText('New password'), 'a long enough one');
    expect(change).toBeDisabled();
    await userEvent.type(screen.getByLabelText('Confirm new password'), 'a long enough one');
    expect(change).toBeEnabled();
  });

  it('asks for a long enough new password and a matching confirmation before calling the server', async () => {
    const api = setup();
    await fill('the old one', 'short', 'short');
    expect(await screen.findByText('Password must be at least 12 characters.')).toBeInTheDocument();

    await userEvent.clear(screen.getByLabelText('New password'));
    await userEvent.type(screen.getByLabelText('New password'), 'a long enough one');
    await userEvent.click(screen.getByRole('button', { name: 'Change password' }));
    expect(await screen.findByText('The two passwords do not match.')).toBeInTheDocument();
    expect(api.count('POST /api/auth/me/password')).toBe(0);
  });

  it('changes it with the current one, then clears the fields', async () => {
    const api = setup({ 'POST /api/auth/me/password': { status: 204 } });
    await fill('the old one', 'a long enough one', 'a long enough one');
    expect(await screen.findByText(/Password changed/)).toBeInTheDocument();
    expect(api.lastBody('POST /api/auth/me/password')).toEqual({
      current_password: 'the old one',
      new_password: 'a long enough one',
    });
    expect(screen.getByLabelText('Current password')).toHaveValue('');
    expect(screen.getByLabelText('New password')).toHaveValue('');
  });

  it('says plainly when the current password is wrong, and stays signed in', async () => {
    setup({ 'POST /api/auth/me/password': { status: 400, json: { detail: 'Current password is incorrect.' } } });
    await fill('guess', 'a long enough one', 'a long enough one');
    expect(await screen.findByText('That is not your current password.')).toBeInTheDocument();
    // Not sent back to sign in, and what was typed is kept for another try.
    expect(screen.getByLabelText('New password')).toHaveValue('a long enough one');
  });

  it('tells you to wait after too many wrong guesses', async () => {
    setup({ 'POST /api/auth/me/password': { status: 429, json: { detail: 'Too many failed login attempts. Try again later.' } } });
    await fill('guess', 'a long enough one', 'a long enough one');
    expect(await screen.findByText('Too many wrong attempts. Wait a few minutes, then try again.')).toBeInTheDocument();
  });

  it('shows the server reason when it was changed elsewhere meanwhile', async () => {
    setup({ 'POST /api/auth/me/password': { status: 409, json: { detail: 'Your password was changed elsewhere. Sign in again.' } } });
    await fill('the old one', 'a long enough one', 'a long enough one');
    expect(await screen.findByText('Your password was changed elsewhere. Sign in again.')).toBeInTheDocument();
  });
});

describe('When the account will not load', () => {
  it('offers Try again, which loads it', async () => {
    let failing = true;
    fakeApi({
      'GET /api/auth/me': () => (failing ? { status: 500, json: { detail: 'database is locked' } } : { json: { user: ADMIN } }),
    });
    renderScreen(<AccountScreen />);
    await screen.findByText('Could not load your account.');
    expect(screen.queryByText(/database is locked/)).not.toBeInTheDocument();
    failing = false;
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByLabelText('Name')).toHaveValue('Alex Morgan');
  });
});
