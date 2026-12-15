import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ADMIN, fakeApi, key, renderScreen } from '../testApi';
import type { FakeApi } from '../testApi';
import { APIKeysScreen } from './APIKeysScreen';

const OTHERS_KEY = key({ id: 11, name: 'Backup script', owner_id: 2, owner_name: 'Sam Rivera' });

function setup(keys: unknown[], extra: Parameters<typeof fakeApi>[0] = {}): FakeApi {
  const api = fakeApi({
    'GET /api/auth/me': { json: { user: ADMIN } },
    'GET /api/api-keys': { json: { keys } },
    ...extra,
  });
  renderScreen(<APIKeysScreen />);
  return api;
}

function row(name: string): HTMLElement {
  const item = screen.getByText(name).closest('li');
  if (item === null) throw new Error(`no row for ${name}`);
  return item;
}

afterEach(() => vi.unstubAllGlobals());

describe('API key list', () => {
  it('shows how much a key is used and how much of its daily limit is spent', async () => {
    setup([
      { ...key({ request_count: 1204, last_used_at: null }), tokens_used_today: 412_000, daily_token_quota: 1_000_000 },
    ]);
    expect(await screen.findByText(/1,204 requests/)).toBeInTheDocument();
    expect(screen.getByText('412,000 of 1,000,000 tokens today')).toBeInTheDocument();
    const meter = screen.getByRole('meter');
    expect(meter).toHaveAttribute('aria-valuenow', '412000');
    expect(meter).toHaveAttribute('aria-valuemax', '1000000');
  });

  it('says when a key has used up its day', async () => {
    setup([{ ...key(), tokens_used_today: 1_200_000, daily_token_quota: 1_000_000 }]);
    expect(await screen.findByText(/limit reached/)).toBeInTheDocument();
    // Never past the end of the scale.
    expect(screen.getByRole('meter')).toHaveAttribute('aria-valuenow', '1000000');
  });

  it('shows no meter for a key with no daily limit, and none for an older server that sends no usage', async () => {
    setup([
      { ...key({ id: 1, name: 'Unlimited' }), tokens_used_today: 5_000, daily_token_quota: 0 },
      key({ id: 2, name: 'Old server' }),
    ]);
    expect(await screen.findByText('5,000 tokens today, no daily limit')).toBeInTheDocument();
    expect(screen.queryByRole('meter')).not.toBeInTheDocument();
  });

  it('marks revoked and expired keys, with Delete instead of Revoke', async () => {
    setup([
      key({ id: 1, name: 'Old one', revoked_at: '2026-02-01T00:00:00Z' }),
      key({ id: 2, name: 'Lapsed', expires_at: '2020-01-01T00:00:00Z' }),
    ]);
    await screen.findByText('Old one');
    expect(within(row('Old one')).getByText('· revoked')).toBeInTheDocument();
    expect(within(row('Old one')).getByText(/revoked 1 Feb 2026/)).toBeInTheDocument();
    expect(within(row('Lapsed')).getByText(/expired 1 Jan 2020/)).toBeInTheDocument();
    expect(within(row('Lapsed')).getByRole('button', { name: 'Delete Lapsed' })).toBeInTheDocument();
    expect(within(row('Lapsed')).queryByRole('button', { name: /^Edit / })).not.toBeInTheDocument();
  });

  it('names each Edit button after its key', async () => {
    setup([key({ id: 1, name: 'First key' }), key({ id: 2, name: 'Second key' })]);
    await screen.findByText('Second key');
    expect(screen.getByRole('button', { name: 'Edit First key' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Edit Second key' })).toBeInTheDocument();
  });

  it('lets you edit only your own active keys, and revoke anyone\'s', async () => {
    setup([key(), OTHERS_KEY]);
    await screen.findByText('Backup script');
    expect(within(row('Shortcut on my phone')).getByRole('button', { name: 'Edit Shortcut on my phone' })).toBeInTheDocument();
    expect(within(row('Backup script')).queryByRole('button', { name: /^Edit / })).not.toBeInTheDocument();
    expect(within(row('Backup script')).getByRole('button', { name: 'Revoke Backup script' })).toBeInTheDocument();
    expect(within(row('Backup script')).getByText(/Sam Rivera/)).toBeInTheDocument();
  });

  it('says so when there are no keys', async () => {
    setup([]);
    expect(await screen.findByText('No API keys yet')).toBeInTheDocument();
  });

  it('offers a retry when the list cannot load', async () => {
    const api = setup([], { 'GET /api/api-keys': { status: 500, json: { detail: 'boom' } } });
    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(api.count('GET /api/api-keys')).toBe(2));
  });
});

describe('Revoke', () => {
  afterEach(() => vi.restoreAllMocks());

  it('asks again first, ignoring a double tap, then revokes', async () => {
    const api = setup([key()], { 'DELETE /api/api-keys/10': { status: 204 } });
    await userEvent.click(await screen.findByRole('button', { name: 'Revoke Shortcut on my phone' }));
    await userEvent.click(screen.getByRole('button', { name: 'Confirm revoke Shortcut on my phone' }));
    expect(api.count('DELETE /api/api-keys/10')).toBe(0);

    vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 1000);
    await userEvent.click(screen.getByRole('button', { name: 'Confirm revoke Shortcut on my phone' }));
    await waitFor(() => expect(api.count('DELETE /api/api-keys/10')).toBe(1));
  });

  it('tells you when it did not work', async () => {
    setup([key()], { 'DELETE /api/api-keys/10': { status: 500, json: { detail: 'The key could not be revoked.' } } });
    await userEvent.click(await screen.findByRole('button', { name: 'Revoke Shortcut on my phone' }));
    vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 1000);
    await userEvent.click(screen.getByRole('button', { name: 'Confirm revoke Shortcut on my phone' }));
    expect(await screen.findByText('The key could not be revoked.')).toBeInTheDocument();
  });
});

describe('New key', () => {
  async function open(): Promise<void> {
    await userEvent.click(await screen.findByRole('button', { name: 'New key' }));
  }
  const submit = (): HTMLElement => within(screen.getByRole('dialog')).getByRole('button', { name: 'Create key' });

  it('needs a name and a scope', async () => {
    const api = setup([]);
    await open();
    await userEvent.click(screen.getByRole('checkbox', { name: /REST API/ }));
    await userEvent.click(submit());
    expect(await screen.findByText('Give the key a name.')).toBeInTheDocument();
    expect(screen.getByText('Choose at least one.')).toBeInTheDocument();
    expect(api.count('POST /api/api-keys')).toBe(0);
  });

  it('makes the key, then shows the secret once and cannot be dismissed by accident', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    const api = setup([], {
      'POST /api/api-keys': { status: 201, json: { api_key: key({ name: 'Home server' }), secret: 'sk-pls-aF82C-the-whole-secret' } },
    });
    await open();
    await userEvent.type(screen.getByLabelText('Name'), 'Home server');
    await userEvent.click(screen.getByRole('checkbox', { name: /MCP/ }));
    await userEvent.click(screen.getByRole('button', { name: '30 days' }));
    await userEvent.click(submit());

    expect(await screen.findByTestId('key-secret')).toHaveTextContent('sk-pls-aF82C-the-whole-secret');
    const body = api.lastBody('POST /api/api-keys') as { name: string; scopes: string[]; expires_at: string };
    expect(body.name).toBe('Home server');
    expect(body.scopes.sort()).toEqual(['api', 'mcp']);
    const days = (new Date(body.expires_at).getTime() - Date.now()) / 86_400_000;
    expect(days).toBeGreaterThan(29);
    expect(days).toBeLessThan(31);

    // Escape and a stray click on the backdrop do not close it: the secret would be lost.
    await userEvent.keyboard('{Escape}');
    await userEvent.click(screen.getByTestId('modal-backdrop'));
    expect(screen.getByTestId('key-secret')).toBeInTheDocument();
    expect(screen.getByText(/Close without copying/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Keep it open' }));

    await userEvent.click(screen.getByRole('button', { name: 'Copy key' }));
    expect(writeText).toHaveBeenCalledWith('sk-pls-aF82C-the-whole-secret');
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: "Done, I've copied it" }));
    await waitFor(() => expect(screen.queryByTestId('key-secret')).not.toBeInTheDocument());
  });

  it('asks before the x closes a key that was not copied', async () => {
    setup([], { 'POST /api/api-keys': { status: 201, json: { api_key: key(), secret: 'sk-pls-unread' } } });
    await open();
    await userEvent.type(screen.getByLabelText('Name'), 'Plain');
    await userEvent.click(submit());
    await screen.findByTestId('key-secret');

    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Close' }));
    expect(screen.getByTestId('key-secret')).toBeInTheDocument();
    expect(screen.getByText(/cannot be shown again/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Keep it open' }));
    expect(screen.queryByText(/Close without copying/)).not.toBeInTheDocument();
    expect(screen.getByTestId('key-secret')).toBeInTheDocument();

    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Close' }));
    await userEvent.click(screen.getByRole('button', { name: 'Close anyway' }));
    await waitFor(() => expect(screen.queryByTestId('key-secret')).not.toBeInTheDocument());
  });

  it('lets the x close a key once it was copied, without asking', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } });
    setup([], { 'POST /api/api-keys': { status: 201, json: { api_key: key(), secret: 'sk-pls-copied' } } });
    await open();
    await userEvent.type(screen.getByLabelText('Name'), 'Plain');
    await userEvent.click(submit());
    await userEvent.click(await screen.findByRole('button', { name: 'Copy key' }));
    await screen.findByRole('button', { name: 'Copied' });

    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Close' }));
    expect(screen.queryByText(/Close without copying/)).not.toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId('key-secret')).not.toBeInTheDocument());
  });

  it('closes on Escape once the key was copied', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } });
    setup([], { 'POST /api/api-keys': { status: 201, json: { api_key: key(), secret: 'sk-pls-copied' } } });
    await open();
    await userEvent.type(screen.getByLabelText('Name'), 'Plain');
    await userEvent.click(submit());
    await userEvent.click(await screen.findByRole('button', { name: 'Copy key' }));
    await screen.findByRole('button', { name: 'Copied' });

    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByTestId('key-secret')).not.toBeInTheDocument());
  });

  it('shows the daily limit the server set on the new key', async () => {
    setup([], {
      'POST /api/api-keys': {
        status: 201,
        json: { api_key: { ...key(), daily_token_quota: 50000, tokens_used_today: 0 }, secret: 'sk-pls-q' },
      },
    });
    await open();
    await userEvent.type(screen.getByLabelText('Name'), 'Plain');
    await userEvent.click(submit());
    expect(await screen.findByText('Daily limit: 50,000 tokens.')).toBeInTheDocument();
  });

  it('cannot be closed while the key is being made, so its secret is never lost', async () => {
    setup([], { 'POST /api/api-keys': { status: 201, json: { api_key: key(), secret: 'sk-pls-held' } } });
    const answer = globalThis.fetch;
    let release = (): void => undefined;
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
        init?.method === 'POST'
          ? new Promise<Response>((resolve) => {
              release = () => resolve(answer(input, init));
            })
          : answer(input, init),
      ),
    );
    await open();
    await userEvent.type(screen.getByLabelText('Name'), 'Plain');
    await userEvent.click(submit());

    const dialog = screen.getByRole('dialog');
    expect(await within(dialog).findByRole('button', { name: 'Creating…' })).toBeDisabled();
    expect(within(dialog).getByRole('button', { name: 'Cancel' })).toBeDisabled();
    await userEvent.keyboard('{Escape}');
    await userEvent.click(screen.getByTestId('modal-backdrop'));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    release();
    expect(await screen.findByTestId('key-secret')).toHaveTextContent('sk-pls-held');
  });

  it('never shows the last secret again when the sheet is next opened', async () => {
    setup([], { 'POST /api/api-keys': { status: 201, json: { api_key: key(), secret: 'sk-pls-old' } } });
    await open();
    await userEvent.type(screen.getByLabelText('Name'), 'Plain');
    await userEvent.click(submit());
    await screen.findByTestId('key-secret');
    await userEvent.click(screen.getByRole('button', { name: "Done, I've copied it" }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    // A secret shown for a single commit is gone before any check runs, but the
    // reveal takes focus as it mounts, so the focus is what gives it away.
    let flashed = false;
    const watch = (): void => {
      if (document.querySelector('[data-testid="key-secret"]') !== null) flashed = true;
    };
    document.addEventListener('focusin', watch);
    await open();
    document.removeEventListener('focusin', watch);
    expect(screen.getByLabelText('Name')).toBeInTheDocument();
    expect(flashed).toBe(false);
  });

  it('sends no expiry for a key left at never', async () => {
    const api = setup([], {
      'POST /api/api-keys': { status: 201, json: { api_key: key(), secret: 'sk-pls-x' } },
    });
    await open();
    await userEvent.type(screen.getByLabelText('Name'), 'Plain');
    await userEvent.click(submit());
    await screen.findByTestId('key-secret');
    expect(api.lastBody('POST /api/api-keys')).toMatchObject({ name: 'Plain', scopes: ['api'], expires_at: null });
  });

  it('says so when the browser will not copy', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn().mockRejectedValue(new Error('denied')) } });
    setup([], { 'POST /api/api-keys': { status: 201, json: { api_key: key(), secret: 'sk-pls-x' } } });
    await open();
    await userEvent.type(screen.getByLabelText('Name'), 'Plain');
    await userEvent.click(submit());
    await userEvent.click(await screen.findByRole('button', { name: 'Copy key' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/Could not copy/);
  });
});

describe('Edit key', () => {
  it('leaves the expiry alone unless one is picked', async () => {
    const api = setup([key({ expires_at: '2030-05-01T00:00:00Z' })], {
      'PATCH /api/api-keys/10': { json: { api_key: key() } },
    });
    await userEvent.click(await screen.findByRole('button', { name: /^Edit / }));
    expect(screen.getByText('Now: expires 1 May 2030.')).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText('Name'));
    await userEvent.type(screen.getByLabelText('Name'), 'Renamed');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.count('PATCH /api/api-keys/10')).toBe(1));
    expect(api.lastBody('PATCH /api/api-keys/10')).toEqual({ name: 'Renamed', scopes: ['api'] });
  });

  it('clears the expiry when Never is picked', async () => {
    const api = setup([key({ expires_at: '2030-05-01T00:00:00Z' })], {
      'PATCH /api/api-keys/10': { json: { api_key: key() } },
    });
    await userEvent.click(await screen.findByRole('button', { name: /^Edit / }));
    await userEvent.click(screen.getByRole('button', { name: 'Never' }));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.lastBody('PATCH /api/api-keys/10')).toMatchObject({ expires_at: null }));
  });
});
