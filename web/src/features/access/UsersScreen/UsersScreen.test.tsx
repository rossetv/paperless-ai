import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ADMIN, fakeApi, key, renderScreen, user } from '../testApi';
import type { FakeApi } from '../testApi';
import { UsersScreen } from './UsersScreen';

const SAM = user();
const PAT = user({ id: 3, username: 'pat.kim', display_name: null, email: null, role: 'readonly', status: 'suspended' });

function setup(extra: Parameters<typeof fakeApi>[0] = {}): FakeApi {
  const api = fakeApi({
    'GET /api/auth/me': { json: { user: ADMIN } },
    'GET /api/users': { json: { users: [ADMIN, SAM, PAT] } },
    'GET /api/api-keys': {
      json: {
        keys: [
          key({ id: 1, owner_id: SAM.id }),
          key({ id: 2, owner_id: SAM.id, revoked_at: '2026-02-01T00:00:00Z' }),
          key({ id: 3, owner_id: SAM.id, expires_at: '2020-01-01T00:00:00Z' }),
        ],
      },
    },
    ...extra,
  });
  renderScreen(<UsersScreen />);
  return api;
}

afterEach(() => vi.unstubAllGlobals());

describe('UsersScreen list', () => {
  it('shows each person with their role, and sends your own row to the account page', async () => {
    setup();
    // The name starts with what is shown and ends by saying the row opens the editor.
    expect(await screen.findByRole('button', { name: /^Sam Rivera, .*, edit$/ })).toBeInTheDocument();
    expect(screen.getByText('Read-only')).toBeInTheDocument();
    // No display name: the username stands in, and the suspension is said.
    const pat = screen.getByRole('button', { name: /^pat\.kim/ });
    expect(within(pat).getByText(/suspended/)).toBeInTheDocument();
    // You are not edited here: that is where your current password is asked for.
    const own = screen.getByRole('link', { name: /Alex Morgan/ });
    expect(own).toHaveAttribute('href', '/settings/account');
    expect(within(own).getByText('(you)')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Alex Morgan/ })).not.toBeInTheDocument();
  });

  it('says so and offers a retry when the list cannot load', async () => {
    const api = setup({ 'GET /api/users': { status: 500, json: { detail: 'boom' } } });
    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(api.count('GET /api/users')).toBe(2));
  });
});

describe('Add user', () => {
  async function openAdd(): Promise<void> {
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }));
  }

  it('refuses a short password and a mismatch without asking the server', async () => {
    const api = setup();
    await openAdd();
    await userEvent.type(screen.getByLabelText('Username'), 'robin.hale');
    await userEvent.type(screen.getByLabelText('Password'), 'short');
    await userEvent.type(screen.getByLabelText('Confirm password'), 'short');
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Add user' }));
    expect(await screen.findByText('Password must be at least 12 characters.')).toBeInTheDocument();

    await userEvent.clear(screen.getByLabelText('Password'));
    await userEvent.type(screen.getByLabelText('Password'), 'a long enough one');
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Add user' }));
    expect(await screen.findByText('The two passwords do not match.')).toBeInTheDocument();
    expect(api.count('POST /api/users')).toBe(0);
  });

  it('asks for a username when it is left empty', async () => {
    const api = setup();
    await openAdd();
    await userEvent.type(screen.getByLabelText('Password'), 'a long enough one');
    await userEvent.type(screen.getByLabelText('Confirm password'), 'a long enough one');
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Add user' }));
    expect(await screen.findByText('Enter a username.')).toBeInTheDocument();
    expect(api.count('POST /api/users')).toBe(0);
  });

  it('creates the account with the password the admin set, leaving blank name and email out', async () => {
    const created = user({ id: 9, username: 'robin.hale', display_name: null, email: null });
    const api = setup({ 'POST /api/users': { status: 201, json: { user: created } } });
    await openAdd();
    await userEvent.type(screen.getByLabelText('Username'), 'robin.hale');
    await userEvent.click(screen.getByRole('radio', { name: 'Admin' }));
    await userEvent.type(screen.getByLabelText('Password'), 'a long enough one');
    await userEvent.type(screen.getByLabelText('Confirm password'), 'a long enough one');
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Add user' }));

    expect(await screen.findByText('Added robin.hale.')).toBeInTheDocument();
    expect(api.lastBody('POST /api/users')).toEqual({
      username: 'robin.hale',
      password: 'a long enough one',
      display_name: null,
      email: null,
      role: 'admin',
    });
    await waitFor(() => expect(api.count('GET /api/users')).toBe(2));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('keeps the sheet open and shows the server reason when the username is taken', async () => {
    setup({ 'POST /api/users': { status: 409, json: { detail: 'That username is already taken.' } } });
    await openAdd();
    await userEvent.type(screen.getByLabelText('Username'), 'sam.rivera');
    await userEvent.type(screen.getByLabelText('Password'), 'a long enough one');
    await userEvent.type(screen.getByLabelText('Confirm password'), 'a long enough one');
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Add user' }));
    expect(await screen.findByText('That username is already taken.')).toBeInTheDocument();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });
});

describe('Edit user', () => {
  async function openSam(api: FakeApi): Promise<void> {
    await userEvent.click(await screen.findByRole('button', { name: /^Sam Rivera/ }));
    expect(api.calls.length).toBeGreaterThan(0);
  }

  it('says what they sign in with', async () => {
    const api = setup();
    await openSam(api);
    expect(within(screen.getByRole('dialog')).getByText('Signs in as sam.rivera')).toBeInTheDocument();
  });

  it('can only save once something changed, and sends only what changed', async () => {
    const api = setup({ 'PATCH /api/users/2': { json: { user: SAM } } });
    await openSam(api);
    const save = screen.getByRole('button', { name: 'Save' });
    expect(save).toBeDisabled();

    await userEvent.click(screen.getByRole('radio', { name: 'Admin' }));
    expect(save).toBeEnabled();
    await userEvent.click(save);
    await waitFor(() => expect(api.lastBody('PATCH /api/users/2')).toEqual({ role: 'admin' }));
    expect(await screen.findByText('Saved Sam Rivera.')).toBeInTheDocument();
  });

  it('removes an email by sending an empty one', async () => {
    const api = setup({ 'PATCH /api/users/2': { json: { user: SAM } } });
    await openSam(api);
    await userEvent.clear(screen.getByLabelText('Email'));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.lastBody('PATCH /api/users/2')).toEqual({ email: '' }));
  });

  it('rejects an email that is not one before asking the server', async () => {
    const api = setup();
    await openSam(api);
    await userEvent.clear(screen.getByLabelText('Email'));
    await userEvent.type(screen.getByLabelText('Email'), 'not an email');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Enter an email like name@example.com.')).toBeInTheDocument();
    expect(api.count('PATCH /api/users/2')).toBe(0);
  });

  it('resets a password and revokes their keys unless told not to', async () => {
    const api = setup({ 'PATCH /api/users/2': { json: { user: SAM } } });
    await openSam(api);
    await userEvent.click(screen.getByText('Reset password'));
    await userEvent.type(screen.getByLabelText('New password'), 'a long enough one');
    await userEvent.type(screen.getByLabelText('Confirm new password'), 'a long enough one');
    // Only the key that is neither revoked nor expired counts.
    const revoke = await screen.findByRole('checkbox', { name: /Also revoke their API keys \(1 active\)/ });
    expect(revoke).toBeChecked();
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(api.lastBody('PATCH /api/users/2')).toEqual({ password: 'a long enough one', revoke_api_keys: true }),
    );
  });

  it('keeps their keys when the box is cleared', async () => {
    const api = setup({ 'PATCH /api/users/2': { json: { user: SAM } } });
    await openSam(api);
    await userEvent.click(screen.getByText('Reset password'));
    await userEvent.type(screen.getByLabelText('New password'), 'a long enough one');
    await userEvent.type(screen.getByLabelText('Confirm new password'), 'a long enough one');
    await userEvent.click(await screen.findByRole('checkbox', { name: /Also revoke/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.lastBody('PATCH /api/users/2')).toEqual({ password: 'a long enough one' }));
  });

  it('suspends at once, without waiting for Save', async () => {
    const api = setup({ 'PATCH /api/users/2': { json: { user: SAM } } });
    await openSam(api);
    await userEvent.click(screen.getByRole('button', { name: 'Suspend' }));
    await waitFor(() => expect(api.lastBody('PATCH /api/users/2')).toEqual({ status: 'suspended' }));
    expect(await screen.findByText('Suspended Sam Rivera.')).toBeInTheDocument();
  });

  it('offers Reactivate for a suspended account', async () => {
    const api = setup({ 'PATCH /api/users/3': { json: { user: PAT } } });
    await userEvent.click(await screen.findByRole('button', { name: /^pat\.kim/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Reactivate' }));
    await waitFor(() => expect(api.lastBody('PATCH /api/users/3')).toEqual({ status: 'active' }));
  });

  describe('delete', () => {
    afterEach(() => vi.restoreAllMocks());

    it('needs a second, deliberate press, and a double tap does not count', async () => {
      const api = setup({ 'DELETE /api/users/2': { status: 204 } });
      await openSam(api);
      await userEvent.click(screen.getByRole('button', { name: 'Delete user' }));
      const confirm = screen.getByRole('button', { name: 'Confirm delete sam.rivera' });
      expect(api.count('DELETE /api/users/2')).toBe(0);

      // Straight away: ignored.
      await userEvent.click(confirm);
      expect(api.count('DELETE /api/users/2')).toBe(0);

      const later = Date.now() + 1000;
      vi.spyOn(Date, 'now').mockReturnValue(later);
      await userEvent.click(screen.getByRole('button', { name: 'Confirm delete sam.rivera' }));
      await waitFor(() => expect(api.count('DELETE /api/users/2')).toBe(1));
      expect(await screen.findByText('Deleted Sam Rivera.')).toBeInTheDocument();
    });

    it('shows why when the server refuses', async () => {
      const api = setup({ 'DELETE /api/users/2': { status: 409, json: { detail: 'The last admin cannot be deleted.' } } });
      await openSam(api);
      await userEvent.click(screen.getByRole('button', { name: 'Delete user' }));
      vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 1000);
      await userEvent.click(screen.getByRole('button', { name: 'Confirm delete sam.rivera' }));
      expect(await screen.findByText('The last admin cannot be deleted.')).toBeInTheDocument();
      // Back to the first step, so a retry is deliberate too.
      expect(screen.getByRole('button', { name: 'Delete user' })).toBeInTheDocument();
    });
  });
});
