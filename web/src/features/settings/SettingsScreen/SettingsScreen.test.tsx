import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { SettingsScreen } from './SettingsScreen';
import { requestSignOut } from '../signOutGuard';

// A complete settings payload — every key the field model references.
const SETTINGS = {
  PAPERLESS_URL: 'http://paperless.lan:8000',
  PAPERLESS_PUBLIC_URL: 'http://paperless.lan:8000',
  PAPERLESS_TOKEN: '********',
  LLM_PROVIDER: 'openai',
  OCR_PROVIDER: 'openai',
  CLASSIFY_PROVIDER: 'openai',
  SEARCH_PLANNER_PROVIDER: 'openai',
  SEARCH_JUDGE_PROVIDER: 'openai',
  SEARCH_ANSWER_PROVIDER: 'openai',
  OPENAI_API_KEY: '********',
  OLLAMA_BASE_URL: 'http://ollama.lan:11434/v1/',
  OCR_MODELS: ['gpt-5.4-mini', 'gpt-5.4'],
  OCR_REASONING_EFFORT: 'low',
  CLASSIFY_MODELS: ['gpt-5.4-mini', 'gpt-5.4'],
  CLASSIFY_REASONING_EFFORT: 'low',
  SEARCH_TOP_K: 10,
  SEARCH_MAX_REFINEMENTS: 1,
  SEARCH_PLANNER_MODEL: 'gpt-5.4-mini',
  SEARCH_PLANNER_REASONING_EFFORT: 'low',
  SEARCH_ANSWER_MODEL: 'gpt-5.4',
  SEARCH_ANSWER_REASONING_EFFORT: 'medium',
  SEARCH_JUDGE_MODEL: 'gpt-5.4-mini',
  SEARCH_JUDGE_REASONING_EFFORT: 'low',
  SEARCH_MAX_CONCURRENT: 4,
  SEARCH_SESSION_TTL: 604800,
  SEARCH_SERVER_HOST: '0.0.0.0',
  SEARCH_SERVER_PORT: 8080,
  SEARCH_GATE_JUDGE: true,
  SEARCH_IDENTITY_AWARE: true,
  SEARCH_JUDGE_RATIONALES: false,
  SEARCH_RELEVANCE_MIN_SIMILARITY: 0.6,
  SEARCH_RELEVANCE_TIER_STRONG: 0.7,
  SEARCH_RELEVANCE_TIER_GOOD: 0.66,
  SEARCH_RELEVANCE_TIER_PARTIAL: 0.6,
  EMBEDDING_PROVIDER: 'openai',
  EMBEDDING_MODEL: 'text-embedding-3-small',
  EMBEDDING_DIMENSIONS: 1536,
  EMBEDDING_MAX_CONCURRENT: 4,
  CHUNK_SIZE: 2000,
  CHUNK_OVERLAP: 256,
  RECONCILE_INTERVAL: 300,
  DELETION_SWEEP_INTERVAL: 3600,
  OCR_DPI: 300,
  OCR_MAX_SIDE: 1600,
  PAGE_WORKERS: 8,
  OCR_INCLUDE_PAGE_MODELS: false,
  OCR_REFUSAL_MARKERS: ['i cannot assist'],
  CLASSIFY_MAX_PAGES: 3,
  CLASSIFY_TAIL_PAGES: 2,
  CLASSIFY_TAG_LIMIT: 5,
  CLASSIFY_TAXONOMY_LIMIT: 100,
  CLASSIFY_MAX_CHARS: 0,
  CLASSIFY_MAX_TOKENS: 0,
  CLASSIFY_HEADERLESS_CHAR_LIMIT: 15000,
  CLASSIFY_DEFAULT_COUNTRY_TAG: 'Ireland',
  CLASSIFY_PERSON_FIELD_ID: 0,
  PRE_TAG_ID: 443,
  POST_TAG_ID: 444,
  OCR_PROCESSING_TAG_ID: 551,
  CLASSIFY_PRE_TAG_ID: 444,
  CLASSIFY_POST_TAG_ID: 0,
  CLASSIFY_PROCESSING_TAG_ID: 0,
  ERROR_TAG_ID: 552,
  DOCUMENT_WORKERS: 4,
  LLM_MAX_CONCURRENT: 0,
  POLL_INTERVAL: 15,
  REQUEST_TIMEOUT: 180,
  MAX_RETRIES: 20,
  MAX_RETRY_BACKOFF_SECONDS: 30,
  SELF_HOSTED_TLS_MIN_VERSION: '1.2',
  LOG_LEVEL: 'INFO',
  LOG_FORMAT: 'console',
};

const SECRET = new Set(['PAPERLESS_TOKEN', 'OPENAI_API_KEY']);
const REINDEX = new Set(['EMBEDDING_PROVIDER', 'EMBEDDING_MODEL', 'CHUNK_SIZE', 'CHUNK_OVERLAP']);

/** Convert the flat map into the wire shape `{ settings: [...] }`. */
function toSettingsBody(
  map: Record<string, unknown>,
  opts: { defaultKeys?: Set<string>; defaultValues?: Record<string, string> } = {},
): {
  settings: {
    key: string;
    value: string | null;
    source: string;
    is_secret: boolean;
    requires_reindex: boolean;
    default_value: string | null;
  }[];
} {
  return {
    settings: Object.entries(map).map(([key, v]) => {
      const isDefault = opts.defaultKeys?.has(key) ?? false;
      const rawValue = Array.isArray(v)
        ? v.join(', ')
        : typeof v === 'boolean'
          ? String(v)
          : String(v);
      return {
        key,
        value: isDefault ? null : rawValue,
        source: isDefault ? 'default' : 'database',
        is_secret: SECRET.has(key),
        requires_reindex: REINDEX.has(key),
        default_value: isDefault ? (opts.defaultValues?.[key] ?? rawValue) : null,
      };
    }),
  };
}

function mockResponse(r: { status: number; body: unknown }): object {
  const serialised = r.body !== null ? JSON.stringify(r.body) : '';
  return {
    ok: r.status >= 200 && r.status < 300,
    status: r.status,
    headers: new Headers(serialised ? { 'content-type': 'application/json' } : {}),
    text: () => Promise.resolve(serialised),
    json: () => Promise.resolve(r.body),
  };
}

const READY = { ready: true, missing: [], items: [{ key: 'admin', ok: true, message: 'An admin account exists.' }] };
const ADMIN = { user: { id: 1, username: 'admin', display_name: 'Admin', email: '', role: 'admin' } };

/**
 * The requests made beside the settings themselves (the catalogue, the setup checklist and the
 * signed-in user), answered here so they never use up a queued settings response.
 */
function sideResponse(url: string): object | undefined {
  if (url.endsWith('/api/settings/providers')) return mockResponse({ status: 404, body: null });
  if (url.endsWith('/api/setup/readiness')) return mockResponse({ status: 200, body: READY });
  if (url.endsWith('/api/auth/me')) return mockResponse({ status: 200, body: ADMIN });
  return undefined;
}

function mockFetchSequence(responses: { status: number; body: unknown }[]): void {
  const queue = [...responses];
  const last = responses.at(-1);
  const fn = vi.fn((url: string) => {
    const side = sideResponse(url);
    if (side !== undefined) return Promise.resolve(side);
    const next = queue.shift() ?? last;
    return Promise.resolve(next === undefined ? undefined : mockResponse(next));
  });
  vi.stubGlobal('fetch', fn);
}

/** The save bar's message, read whole though its count and breakdown are separate spans. */
function saveBarMessage(pattern: RegExp) {
  return (_: string, el: Element | null): boolean =>
    el !== null &&
    pattern.test(el.textContent ?? '') &&
    !Array.from(el.children).some((child) => pattern.test(child.textContent ?? ''));
}

/** A connection's status line, which sits beside its Test in the Status card. */
function connectionStatus(name: string): HTMLElement {
  const line = screen.getByRole('button', { name: `Test ${name}` }).parentElement;
  if (line === null) throw new Error(`no status line for ${name}`);
  return within(line).getByRole('status');
}

function renderScreen(path = '/settings/advanced', client = newClient()) {
  // useBlocker needs a data router; /library stands in for any other in-app page.
  const router = createMemoryRouter(
    [
      { path: '/settings', element: <SettingsScreen /> },
      { path: '/settings/advanced', element: <SettingsScreen /> },
      { path: '/library', element: <p>Library page</p> },
      { path: '/login', element: <p>Login page</p> },
      { path: '/setup', element: <p>Setup wizard</p> },
    ],
    { initialEntries: [path] },
  );
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

function newClient(): QueryClient {
  return new QueryClient({
    // Never stale: a second reader of the settings mounting must not refetch and use up a queued response.
    defaultOptions: { queries: { retry: false, staleTime: Infinity }, mutations: { retry: false } },
  });
}

describe('SettingsScreen', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('shows a loading placeholder before the fetch resolves', () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    expect(screen.getByRole('status')).toHaveTextContent(/loading settings/i);
  });

  it('opens on Connections: Paperless and the AI provider, and none of the other sections', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen('/settings');
    const paperless = await screen.findByRole('group', { name: 'Paperless' });
    expect(screen.getByRole('heading', { level: 1, name: 'Connections' })).toBeInTheDocument();
    expect(await screen.findByRole('navigation', { name: 'Admin sections' })).toBeInTheDocument();
    expect(within(paperless).getByRole('textbox', { name: 'Address' })).toHaveValue('http://paperless.lan:8000');
    expect(within(paperless).getByRole('button', { name: 'Replace' })).toBeInTheDocument();
    expect(within(paperless).getByRole('button', { name: 'Test Paperless' })).toBeInTheDocument();
    const ai = screen.getByRole('group', { name: 'AI provider' });
    expect(within(ai).getByRole('radiogroup', { name: 'AI provider' })).toBeInTheDocument();
    expect(within(ai).getByRole('combobox', { name: 'Answer model' })).toBeInTheDocument();
    expect(within(ai).getByLabelText('API key')).toBeInTheDocument();
    expect(within(ai).getByRole('button', { name: 'Test OpenAI' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { level: 2 })).toBeNull();
    expect(screen.queryByRole('navigation', { name: 'Settings sections' })).toBeNull();
  });

  it('puts every other setting under Advanced, in seven titled sections', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await screen.findByRole('heading', { level: 2, name: 'Services' });
    expect(screen.getByRole('heading', { level: 1, name: 'Advanced' })).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: 'Settings sections' })).toBeInTheDocument();
    // No "AI providers" heading: provider choice lives on each step's card.
    for (const name of [
      'Services',
      'Reading scans',
      'Sorting and tagging',
      'Search index',
      'Answers',
      'Background work',
      'Logs',
    ]) {
      expect(screen.getByRole('heading', { level: 2, name })).toBeInTheDocument();
    }
    expect(
      screen.queryByRole('heading', { level: 2, name: 'AI providers' }),
    ).toBeNull();
  });

  it('shows plain words and Try again when the fetch fails, never the server detail', async () => {
    mockFetchSequence([{ status: 500, body: { detail: 'boom' } }]);
    renderScreen();
    expect(await screen.findByText(/could not load/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
    expect(screen.queryByText(/boom/)).not.toBeInTheDocument();
  });

  it('keeps the loaded settings when a later refetch fails', async () => {
    mockFetchSequence([
      { status: 200, body: toSettingsBody(SETTINGS) },
      { status: 500, body: { detail: 'boom' } },
    ]);
    const client = newClient();
    renderScreen('/settings/advanced', client);
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await client.invalidateQueries();
    await waitFor(() =>
      expect(client.getQueryCache().findAll().some((q) => q.state.status === 'error')).toBe(true),
    );
    expect(screen.queryByText(/could not load/i)).not.toBeInTheDocument();
    expect(screen.getByRole('spinbutton', { name: 'Documents per answer' })).toBeInTheDocument();
  });

  it('scrolls to the section named in the url once the settings have loaded', async () => {
    const scrollTo = vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    const client = newClient();
    renderScreen('/settings/advanced#search', client);
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    expect(scrollTo).toHaveBeenCalledTimes(1);
    expect(scrollTo).toHaveBeenCalledWith(expect.objectContaining({ behavior: 'instant' }));
    scrollTo.mockRestore();
  });

  it('binds a field to its fetched value', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    expect(await screen.findByRole('spinbutton', { name: 'Documents per answer' })).toHaveValue(10);
  });

  it('shows no unsaved-changes count and a hidden SaveBar initially', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await screen.findByRole('heading', { level: 2, name: 'Services' });
    // The SaveBar stays in the DOM, hidden via inert + CSS transform.
    const message = screen.queryByText(/unsaved change/i);
    if (message !== null) {
      expect(message.closest('[inert]')).not.toBeNull();
    }
  });

  it('shows an unsaved-changes count in the SaveBar after an edit', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    expect(screen.getByText(/1 unsaved change/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^save/i })).toBeEnabled();
  });

  it('Discard reverts every edit', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    const topK = await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    await userEvent.click(screen.getByRole('button', { name: /discard/i }));
    expect(topK).toHaveValue(10);
    const message = screen.queryByText(/unsaved change/i);
    if (message !== null) {
      expect(message.closest('[inert]')).not.toBeNull();
    }
  });

  it('Save PUTs only the changed keys, as a string changes map', async () => {
    mockFetchSequence([
      { status: 200, body: toSettingsBody(SETTINGS) },
      { status: 200, body: toSettingsBody({ ...SETTINGS, SEARCH_TOP_K: 11 }) },
    ]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    await waitFor(() => {
      const calls = (fetch as ReturnType<typeof vi.fn>).mock.calls;
      const put = calls.find((c) => (c[1] as RequestInit).method === 'PUT');
      expect(put).toBeDefined();
      expect(JSON.parse((put![1] as RequestInit).body as string)).toEqual({
        changes: { SEARCH_TOP_K: '11' },
      });
    });
  });

  it('clears the unsaved count after a successful save', async () => {
    mockFetchSequence([
      { status: 200, body: toSettingsBody(SETTINGS) },
      { status: 200, body: toSettingsBody({ ...SETTINGS, SEARCH_TOP_K: 11 }) },
    ]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    await waitFor(() => {
      const message = screen.queryByText(/unsaved change/i);
      if (message !== null) {
        expect(message.closest('[inert]')).not.toBeNull();
      }
    });
  });

  it('shows a re-indexing toast when the save response flags reindex_triggered', async () => {
    mockFetchSequence([
      { status: 200, body: toSettingsBody(SETTINGS) },
      {
        status: 200,
        body: {
          ...toSettingsBody({ ...SETTINGS, SEARCH_TOP_K: 11 }),
          reindex_triggered: true,
        },
      },
    ]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    // Match the toast-only phrase, not the per-field "re-indexes on save" notes.
    expect(
      await screen.findByText(/re-indexing every document/i),
    ).toBeInTheDocument();
  });

  // Activates Save the way a keyboard user does: focus it and press Enter.
  async function saveWithKeyboard(): Promise<void> {
    screen.getByRole('button', { name: /^save/i }).focus();
    await userEvent.keyboard('{Enter}');
  }

  // Holds the save request open; the returned function lets it finish.
  function holdSave(): (body?: object) => void {
    let resolvePut: (value: object) => void = () => {};
    const put = new Promise((resolve) => {
      resolvePut = resolve;
    });
    (fetch as ReturnType<typeof vi.fn>).mockImplementation((url: string, init?: RequestInit) =>
      init?.method === 'PUT'
        ? put
        : Promise.resolve(sideResponse(url) ?? mockResponse({ status: 200, body: toSettingsBody(SETTINGS) })),
    );
    return () =>
      resolvePut(mockResponse({ status: 200, body: toSettingsBody({ ...SETTINGS, SEARCH_TOP_K: 11 }) }));
  }

  it('confirms a plain save with a toast and returns focus to the field last edited', async () => {
    mockFetchSequence([
      { status: 200, body: toSettingsBody(SETTINGS) },
      { status: 200, body: toSettingsBody({ ...SETTINGS, SEARCH_TOP_K: 11 }) },
    ]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    await saveWithKeyboard();
    expect(await screen.findByText('Settings saved.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Increase Documents per answer' })).toHaveFocus();
  });

  it('puts focus on the heading, not the field, after a pointer save so no keyboard opens', async () => {
    mockFetchSequence([
      { status: 200, body: toSettingsBody(SETTINGS) },
      { status: 200, body: toSettingsBody({ ...SETTINGS, SEARCH_TOP_K: 11 }) },
    ]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    await screen.findByText('Settings saved.');
    expect(screen.getByRole('heading', { level: 1, name: 'Advanced' })).toHaveFocus();
  });

  it('falls back to the heading when no field was focused, without scrolling the page', async () => {
    mockFetchSequence([
      { status: 200, body: toSettingsBody(SETTINGS) },
      { status: 200, body: toSettingsBody({ ...SETTINGS, SEARCH_TOP_K: 11 }) },
    ]);
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    // fireEvent does not move focus, so no field is remembered and focus rests on the body.
    fireEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    fireEvent.click(screen.getByRole('button', { name: /^save/i }));
    await screen.findByText('Settings saved.');
    const heading = screen.getByRole('heading', { level: 1, name: 'Advanced' });
    expect(heading).toHaveFocus();
    const headingCall = focus.mock.contexts.findIndex((el) => el === heading);
    expect(focus.mock.calls[headingCall]).toEqual([{ preventScroll: true }]);
    focus.mockRestore();
  });

  it('keeps focus on Save while a save is pending and sends only one request', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    let resolvePut: (value: object) => void = () => {};
    const put = new Promise((resolve) => {
      resolvePut = resolve;
    });
    (fetch as ReturnType<typeof vi.fn>).mockImplementation((url: string, init?: RequestInit) =>
      init?.method === 'PUT'
        ? put
        : Promise.resolve(sideResponse(url) ?? mockResponse({ status: 200, body: toSettingsBody(SETTINGS) })),
    );
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    // A text query: role queries over the whole settings form are slow enough to time out.
    const saving = (await screen.findByText('Saving…')).closest('button');
    expect(saving).toHaveFocus();
    expect(saving).toBeEnabled();
    await userEvent.click(saving as HTMLButtonElement);
    await userEvent.keyboard('{Enter}');
    const puts = (fetch as ReturnType<typeof vi.fn>).mock.calls.filter(
      (c) => (c[1] as RequestInit | undefined)?.method === 'PUT',
    );
    expect(puts).toHaveLength(1);
    resolvePut(mockResponse({ status: 200, body: toSettingsBody({ ...SETTINGS, SEARCH_TOP_K: 11 }) }));
    expect(await screen.findByText('Settings saved.')).toBeInTheDocument();
  });

  it('keeps focus on an enabled Save while the save runs and after it fails', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    let rejectPut: (value: object) => void = () => {};
    const put = new Promise((resolve) => {
      rejectPut = resolve;
    });
    (fetch as ReturnType<typeof vi.fn>).mockImplementation(() => put);
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    const saving = (await screen.findByText('Saving…')).closest('button') as HTMLButtonElement;
    expect(saving).toBeEnabled();
    expect(saving).toBe(document.activeElement);
    rejectPut(mockResponse({ status: 422, body: { detail: 'SEARCH_TOP_K is out of range' } }));
    await screen.findByRole('alert');
    const save = screen.getByRole('button', { name: /^save/i });
    expect(save).toBeEnabled();
    expect(save).toBe(document.activeElement);
  });

  it('returns focus to the field last edited after a save that starts a re-index', async () => {
    mockFetchSequence([
      { status: 200, body: toSettingsBody(SETTINGS) },
      {
        status: 200,
        body: {
          ...toSettingsBody({ ...SETTINGS, SEARCH_TOP_K: 11 }),
          reindex_triggered: true,
        },
      },
    ]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    await saveWithKeyboard();
    await screen.findByText(/re-indexing every document/i);
    expect(screen.getByRole('button', { name: 'Increase Documents per answer' })).toHaveFocus();
  });

  it('leaves focus on an element outside the settings the person moved to while a slow save finishes', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    const finish = holdSave();
    await saveWithKeyboard();
    await screen.findByText('Saving…');
    // An element outside the screen is never remembered as the last field.
    const elsewhere = document.body.appendChild(document.createElement('button'));
    act(() => elsewhere.focus());
    finish();
    await screen.findByText('Settings saved.');
    expect(elsewhere).toHaveFocus();
    elsewhere.remove();
  });

  it('falls back to the heading when the remembered field is disabled before the save finishes', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    const increase = screen.getByRole('button', { name: 'Increase Documents per answer' });
    await userEvent.click(increase);
    const finish = holdSave();
    await saveWithKeyboard();
    await screen.findByText('Saving…');
    increase.setAttribute('disabled', '');
    finish();
    await screen.findByText('Settings saved.');
    expect(screen.getByRole('heading', { level: 1, name: 'Advanced' })).toHaveFocus();
  });

  it('clears the saved notice when a later save fails', async () => {
    mockFetchSequence([
      { status: 200, body: toSettingsBody(SETTINGS) },
      { status: 200, body: toSettingsBody({ ...SETTINGS, SEARCH_TOP_K: 11 }) },
    ]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    await screen.findByText('Settings saved.');
    (fetch as ReturnType<typeof vi.fn>).mockImplementation((url: string) =>
      Promise.resolve(sideResponse(url) ?? mockResponse({ status: 422, body: { detail: 'SEARCH_TOP_K is out of range' } })),
    );
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    await screen.findByRole('alert');
    expect(screen.queryByText('Settings saved.')).not.toBeInTheDocument();
  });

  it('clears the re-index notice when a later plain save succeeds', async () => {
    mockFetchSequence([
      { status: 200, body: toSettingsBody(SETTINGS) },
      {
        status: 200,
        body: { ...toSettingsBody({ ...SETTINGS, SEARCH_TOP_K: 11 }), reindex_triggered: true },
      },
    ]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    await screen.findByText(/re-indexing every document/i);
    (fetch as ReturnType<typeof vi.fn>).mockImplementation((url: string) =>
      Promise.resolve(sideResponse(url) ?? mockResponse({ status: 200, body: toSettingsBody({ ...SETTINGS, SEARCH_TOP_K: 12 }) })),
    );
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    await screen.findByText('Settings saved.');
    expect(screen.queryByText(/re-indexing every document/i)).not.toBeInTheDocument();
  });

  it('shows the server error in a toast and keeps the edit when the save fails', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    const topK = await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    // Later calls (the PUT) fail; the first (GET) already resolved.
    (fetch as ReturnType<typeof vi.fn>).mockImplementation((url: string) =>
      Promise.resolve(sideResponse(url) ?? mockResponse({ status: 422, body: { detail: 'SEARCH_TOP_K is out of range' } })),
    );
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent('SEARCH_TOP_K is out of range');
    expect(topK).toHaveValue(11);
  });

  it('warns before unload only while there are unsaved changes', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    const fire = (): boolean =>
      window.dispatchEvent(new Event('beforeunload', { cancelable: true }));
    expect(fire()).toBe(true);
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    expect(fire()).toBe(false);
    await userEvent.click(screen.getByRole('button', { name: /discard/i }));
    expect(fire()).toBe(true);
  });

  describe('leaving with unsaved changes', () => {
    async function editTopK(): Promise<HTMLElement> {
      const topK = await screen.findByRole('spinbutton', { name: 'Documents per answer' });
      await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
      return topK;
    }

    it('asks before an in-app navigation away, with Stay focused', async () => {
      mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
      const router = renderScreen();
      await editTopK();
      await act(() => router.navigate('/library'));
      const dialog = await screen.findByRole('dialog', { name: 'Leave without saving?' });
      expect(within(dialog).getByText('Your changes to settings will be lost.')).toBeInTheDocument();
      // The dialog moves focus on the next frame.
      await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Stay' })).toHaveFocus());
      expect(router.state.location.pathname).toBe('/settings/advanced');
    });

    it('keeps the edits and the place on Stay, and on Escape', async () => {
      mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
      const router = renderScreen();
      const topK = await editTopK();
      await act(() => router.navigate('/library'));
      await userEvent.click(await screen.findByRole('button', { name: 'Stay' }));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(router.state.location.pathname).toBe('/settings/advanced');
      expect(topK).toHaveValue(11);
      await act(() => router.navigate('/library'));
      await screen.findByRole('dialog');
      await userEvent.keyboard('{Escape}');
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(router.state.location.pathname).toBe('/settings/advanced');
      expect(topK).toHaveValue(11);
    });

    it('goes on Leave', async () => {
      mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
      const router = renderScreen();
      await editTopK();
      await act(() => router.navigate('/library'));
      await userEvent.click(await screen.findByRole('button', { name: 'Leave' }));
      expect(await screen.findByText('Library page')).toBeInTheDocument();
      expect(router.state.location.pathname).toBe('/library');
    });

    it('does not ask when nothing is unsaved or after Discard', async () => {
      mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
      const router = renderScreen();
      await editTopK();
      await userEvent.click(screen.getByRole('button', { name: /discard/i }));
      await act(() => router.navigate('/library'));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(router.state.location.pathname).toBe('/library');
    });

    it('does not ask after a save', async () => {
      mockFetchSequence([
        { status: 200, body: toSettingsBody(SETTINGS) },
        { status: 200, body: { ...toSettingsBody({ ...SETTINGS, SEARCH_TOP_K: 11 }), reindex_triggered: false } },
      ]);
      const router = renderScreen();
      await editTopK();
      await userEvent.click(screen.getByRole('button', { name: /^save/i }));
      await screen.findByText('Settings saved.');
      await act(() => router.navigate('/library'));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(router.state.location.pathname).toBe('/library');
    });

    it('lets a sign-out through to /login without asking', async () => {
      mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
      const router = renderScreen();
      await editTopK();
      await act(() => router.navigate('/login'));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(router.state.location.pathname).toBe('/login');
    });

    it('never asks for a section change within Settings', async () => {
      mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
      const router = renderScreen();
      await editTopK();
      await act(() => router.navigate('/settings/advanced#logging'));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(router.state.location.hash).toBe('#logging');
    });

    it('never asks between Connections and Advanced, and keeps the edits made on either', async () => {
      mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
      const router = renderScreen();
      await editTopK();
      await act(() => router.navigate('/settings'));
      const address = await screen.findByRole('textbox', { name: 'Address' });
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      await userEvent.type(address, '/x');
      expect(screen.getByText(/2 unsaved changes/)).toBeInTheDocument();
      await act(() => router.navigate('/settings/advanced'));
      expect(await screen.findByRole('spinbutton', { name: 'Documents per answer' })).toHaveValue(11);
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });

  it('shows no re-indexing toast when the save does not trigger one', async () => {
    mockFetchSequence([
      { status: 200, body: toSettingsBody(SETTINGS) },
      {
        status: 200,
        body: {
          ...toSettingsBody({ ...SETTINGS, SEARCH_TOP_K: 11 }),
          reindex_triggered: false,
        },
      },
    ]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    await waitFor(() => {
      const put = (fetch as ReturnType<typeof vi.fn>).mock.calls.find(
        (c) => (c[1] as RequestInit).method === 'PUT',
      );
      expect(put).toBeDefined();
    });
    expect(screen.queryByText(/re-indexing every document/i)).toBeNull();
  });

  it('gives every connection its own Test, whichever provider runs the steps', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await screen.findByRole('heading', { level: 2, name: 'Services' });
    // Every AI service is shown under Advanced regardless of LLM_PROVIDER.
    expect(screen.getByRole('button', { name: 'Test OpenAI' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Test Anthropic' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Test Ollama' })).toBeInTheDocument();
  });

  it('keeps a key Connected after saving the value it was tested on', async () => {
    let saved = false;
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, init?: RequestInit) => {
        const side = sideResponse(url);
        if (side !== undefined) return Promise.resolve(side);
        if (url.endsWith('/api/settings/test-connection')) {
          return Promise.resolve(mockResponse({ status: 200, body: { ok: true } }));
        }
        if (init?.method === 'PUT') saved = true;
        const settings = saved ? { ...SETTINGS, ANTHROPIC_API_KEY: '********' } : SETTINGS;
        return Promise.resolve(mockResponse({ status: 200, body: toSettingsBody(settings) }));
      }),
    );
    renderScreen();
    await screen.findByRole('group', { name: 'Anthropic' });
    await userEvent.type(screen.getByLabelText('Anthropic API key'), 'sk-ant-new');
    await userEvent.click(screen.getByRole('button', { name: 'Test Anthropic' }));
    await waitFor(() => expect(connectionStatus('Anthropic')).toHaveTextContent('Connected'));

    await userEvent.click(screen.getByRole('button', { name: /^save/i }));

    await waitFor(() => expect(screen.getByLabelText('Anthropic API key')).toHaveValue('********'));
    expect(connectionStatus('Anthropic')).toHaveTextContent('Connected');
  });

  it('co-locates a Provider radiogroup on each pipeline step (no separate AI providers section)', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await screen.findByRole('heading', { level: 2, name: 'Reading scans' });

    // OCR, Classification and Indexing each carry a "Provider" radiogroup.
    const ocrRegion = screen.getByRole('region', { name: 'Reading scans' });
    expect(
      within(ocrRegion).getByRole('radiogroup', { name: 'Provider' }),
    ).toBeInTheDocument();
    const indexingRegion = screen.getByRole('region', { name: 'Search index' });
    expect(
      within(indexingRegion).getByRole('radiogroup', { name: 'Provider' }),
    ).toBeInTheDocument();

    // Search has an independent provider radiogroup per sub-step.
    const searchRegion = screen.getByRole('region', { name: 'Answers' });
    for (const name of ['Question reader provider', 'Document checker provider', 'Answer writer provider']) {
      expect(
        within(searchRegion).getByRole('radiogroup', { name }),
      ).toBeInTheDocument();
    }
  });

  it('cross-section conditional: EMBEDDING_PROVIDER=openai renders a combobox for Embedding model', async () => {
    // SETTINGS seeds EMBEDDING_PROVIDER='openai', so the Indexing control resolves to a select.
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await screen.findByRole('heading', { level: 2, name: 'Search index' });
    expect(screen.getByRole('combobox', { name: 'Embedding model' })).toBeInTheDocument();
  });

  it('cross-section conditional: EMBEDDING_PROVIDER=ollama renders a textbox for Embedding model', async () => {
    // With 'ollama' the Indexing control falls back to free text.
    const ollamaSettings = { ...SETTINGS, EMBEDDING_PROVIDER: 'ollama' };
    mockFetchSequence([{ status: 200, body: toSettingsBody(ollamaSettings) }]);
    renderScreen();
    await screen.findByRole('heading', { level: 2, name: 'Search index' });
    expect(screen.getByRole('textbox', { name: 'Embedding model' })).toBeInTheDocument();
  });

  it('reindex pill is present inside the Indexing region for the Embeddings card', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    // EMBEDDING_PROVIDER is a reindex key in the Indexing region, so the amber pill appears there.
    const indexingRegion = await screen.findByRole('region', { name: 'Search index' });
    const pills = Array.from(indexingRegion.querySelectorAll('*')).filter(
      (el) => el.textContent?.match(/re-indexes on save/i),
    );
    expect(pills.length).toBeGreaterThan(0);
  });

  it("shows the OCR reasoning-effort row when OCR is on OpenAI", async () => {
    mockFetchSequence([
      { status: 200, body: toSettingsBody({ ...SETTINGS, OCR_PROVIDER: 'openai' }) },
    ]);
    renderScreen();
    const ocrRegion = await screen.findByRole('region', { name: 'Reading scans' });
    expect(
      within(ocrRegion).getByRole('radiogroup', { name: 'Reasoning effort' }),
    ).toBeInTheDocument();
  });

  it("hides the OCR reasoning-effort row when OCR is on Ollama (OpenAI-only param)", async () => {
    mockFetchSequence([
      { status: 200, body: toSettingsBody({ ...SETTINGS, OCR_PROVIDER: 'ollama' }) },
    ]);
    renderScreen();
    const ocrRegion = await screen.findByRole('region', { name: 'Reading scans' });
    expect(
      within(ocrRegion).queryByRole('radiogroup', { name: 'Reasoning effort' }),
    ).toBeNull();
  });

  it('shows a reindex pill on a re-index key', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    const pills = await screen.findAllByText(/re-indexes on save/i);
    expect(pills.length).toBeGreaterThan(0);
  });

  it('shows the coded default value in the control when source is default', async () => {
    mockFetchSequence([
      {
        status: 200,
        body: toSettingsBody(SETTINGS, {
          defaultKeys: new Set(['SEARCH_TOP_K']),
          defaultValues: { SEARCH_TOP_K: '10' },
        }),
      },
    ]);
    renderScreen();
    expect(await screen.findByRole('spinbutton', { name: 'Documents per answer' })).toHaveValue(10);
  });

  it('shows a default badge on a key whose source is default', async () => {
    mockFetchSequence([
      {
        status: 200,
        body: toSettingsBody(SETTINGS, {
          defaultKeys: new Set(['SEARCH_TOP_K']),
          defaultValues: { SEARCH_TOP_K: '10' },
        }),
      },
    ]);
    renderScreen();
    await screen.findByRole('heading', { level: 2, name: 'Answers' });
    expect(screen.getByText('Default')).toBeInTheDocument();
  });

  it('shows a default badge on a saved key whose value is its default', async () => {
    const body = toSettingsBody(SETTINGS);
    body.settings = body.settings.map((item) =>
      item.key === 'SEARCH_TOP_K' ? { ...item, value: '10', default_value: '10' } : item,
    );
    mockFetchSequence([{ status: 200, body }]);
    renderScreen();
    await screen.findByRole('heading', { level: 2, name: 'Answers' });
    expect(screen.getByText('Default')).toBeInTheDocument();
  });

  it('tags the value shown as default, saved or not', async () => {
    mockFetchSequence([
      {
        status: 200,
        body: toSettingsBody(SETTINGS, {
          defaultKeys: new Set(['SEARCH_TOP_K']),
          defaultValues: { SEARCH_TOP_K: '10' },
        }),
      },
    ]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    expect(screen.queryByText('Default')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Decrease Documents per answer' }));
    expect(screen.getByText('Default')).toBeInTheDocument();
  });

  it('tags an unsaved value equal to the default as default', async () => {
    const body = toSettingsBody(SETTINGS);
    body.settings = body.settings.map((item) =>
      item.key === 'SEARCH_TOP_K' ? { ...item, value: '11', default_value: '10' } : item,
    );
    mockFetchSequence([{ status: 200, body }]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    expect(screen.queryByText('Default')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Decrease Documents per answer' }));
    expect(screen.getByText('Default')).toBeInTheDocument();
  });

  it('warns in the save bar, and on Save, when a reindex key is edited', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Piece size' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Piece size' }));
    // Scope to the SaveBar (the aria-live region) to avoid matching the per-field marks.
    const saveBar = document.querySelector('[data-save-bar]') as HTMLElement;
    expect(saveBar.textContent).toMatch(/re-indexes every document/i);
    expect(within(saveBar).getByRole('button', { name: 'Save and re-index' })).toBeInTheDocument();
  });

  it('gives no re-index warning when only a non-reindex key is edited', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    const saveBar = document.querySelector('[data-save-bar]') as HTMLElement;
    expect(saveBar.textContent).not.toMatch(/re-index/i);
    expect(within(saveBar).getByRole('button', { name: 'Save' })).toBeInTheDocument();
  });

  describe('anthropic provider', () => {
    const CATALOGUE_MODELS = [
      { id: 'claude-opus-4-1', label: 'Claude Opus 4.1', in: 15, out: 75, current: false },
      { id: 'claude-fable-5-2', label: 'Claude Fable 5.2', in: 8, out: 40, current: true },
      { id: 'claude-opus-5-5', label: 'Claude Opus 5.5', in: 4, out: 20, current: true },
      { id: 'claude-sonnet-5-5', label: 'Claude Sonnet 5.5', in: 2, out: 10, current: true },
      { id: 'claude-haiku-5-5', label: 'Claude Haiku 5.5', in: 0.1, out: 0.5, current: true },
    ].map((m) => ({
      id: m.id,
      label: m.label,
      input_per_mtok: m.in,
      output_per_mtok: m.out,
      cache_read_per_mtok: null,
      current: m.current,
    }));

    function defaults(tag: string, model: string, effort: string) {
      return {
        ocr: { models: [model], effort },
        classify: { models: [model], effort },
        planner: { model, effort },
        judge: { model, effort },
        answer: { model, effort },
      };
    }

    const CATALOGUE = {
      providers: {
        openai: { defaults: defaults('o', 'gpt-6-luna', 'low'), models: [] },
        anthropic: {
          defaults: {
            ...defaults('a', 'claude-sonnet-5-5', 'none'),
            answer: { model: 'claude-opus-5-5', effort: 'medium' },
          },
          models: CATALOGUE_MODELS,
        },
        ollama: { defaults: defaults('l', 'gemma3:12b', 'none'), models: [] },
      },
    };

    /** Serves settings and the catalogue by URL, and a plain echo for a save. */
    function mockApi(
      settings: Record<string, unknown> = SETTINGS,
      opts: Parameters<typeof toSettingsBody>[1] = {},
    ): void {
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string) => {
          if (url.endsWith('/api/settings/providers')) {
            return Promise.resolve(mockResponse({ status: 200, body: CATALOGUE }));
          }
          const side = sideResponse(url);
          if (side !== undefined) return Promise.resolve(side);
          // A Claude key is stored, so switching a step to Anthropic can be saved.
          const body = toSettingsBody({ ANTHROPIC_API_KEY: '********', ...settings }, opts);
          return Promise.resolve(mockResponse({ status: 200, body }));
        }),
      );
    }

    /** Renders the screen and waits for settings and the catalogue to land. */
    async function renderApi(
      settings: Record<string, unknown> = SETTINGS,
      opts: Parameters<typeof toSettingsBody>[1] = {},
      path = '/settings/advanced',
    ): Promise<void> {
      mockApi(settings, opts);
      const client = newClient();
      renderScreen(path, client);
      await (path === '/settings'
        ? screen.findByRole('group', { name: 'AI provider' })
        : screen.findByRole('region', { name: 'Answers' }));
      await waitFor(() => expect(client.isFetching()).toBe(0));
    }

    async function openSearch(settings?: Record<string, unknown>) {
      await renderApi(settings);
      return screen.getByRole('region', { name: 'Answers' });
    }

    it('locks the step provider switch and says why when the catalogue cannot load', async () => {
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string) =>
          Promise.resolve(
            url.endsWith('/api/settings/providers')
              ? mockResponse({ status: 500, body: { detail: 'boom' } })
              : (sideResponse(url) ?? mockResponse({ status: 200, body: toSettingsBody(SETTINGS) })),
          ),
        ),
      );
      renderScreen('/settings/advanced', newClient());
      const ocr = await screen.findByRole('region', { name: 'Reading scans' });
      await waitFor(() =>
        expect(within(ocr).getByText(/provider list failed to load/)).toBeInTheDocument(),
      );
      const anthropic = within(ocr).getByRole('radio', { name: 'Anthropic' });
      expect(anthropic).toBeDisabled();
      await userEvent.click(anthropic);
      expect(screen.getByText(/^0 unsaved changes/)).toBeInTheDocument();
    });

    it('lets the step provider switch once the catalogue has loaded', async () => {
      await renderApi();
      const ocr = screen.getByRole('region', { name: 'Reading scans' });
      const anthropic = within(ocr).getByRole('radio', { name: 'Anthropic' });
      expect(anthropic).toBeEnabled();
      await userEvent.click(anthropic);
      expect(
        await screen.findByText(saveBarMessage(/^[1-9]\d* unsaved changes? · 1 provider/)),
      ).toBeInTheDocument();
      expect(screen.queryByText(/^0 unsaved changes/)).toBeNull();
      const list = await within(ocr).findByRole('list', { name: 'Models, in order items' });
      expect(within(list).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
        expect.stringContaining('Claude Sonnet 5.5'),
      ]);
    });

    it('locks the Ollama provider option until OLLAMA_BASE_URL is configured', async () => {
      await renderApi({ ...SETTINGS, OLLAMA_BASE_URL: '' });
      const ocrRegion = screen.getByRole('region', { name: 'Reading scans' });
      const providerGroup = within(ocrRegion).getByRole('radiogroup', { name: 'Provider' });
      expect(within(providerGroup).getByRole('radio', { name: 'Ollama' })).toBeDisabled();
      // OpenAI stays selectable: only the unconfigured provider is locked.
      expect(within(providerGroup).getByRole('radio', { name: 'OpenAI' })).toBeEnabled();
    });

    it('unlocks the Ollama provider option once OLLAMA_BASE_URL is set', async () => {
      await renderApi();
      const ocrRegion = screen.getByRole('region', { name: 'Reading scans' });
      const providerGroup = within(ocrRegion).getByRole('radiogroup', { name: 'Provider' });
      expect(within(providerGroup).getByRole('radio', { name: 'Ollama' })).toBeEnabled();
    });

    const optionTexts = (select: HTMLElement): string[] =>
      within(select)
        .getAllByRole('option')
        .map((o) => o.textContent ?? '');

    it('lists Claude models current first with prices, the default marked, then older, then Other', async () => {
      const region = await openSearch({
        ...SETTINGS,
        SEARCH_ANSWER_PROVIDER: 'anthropic',
        SEARCH_ANSWER_MODEL: 'claude-opus-5-5',
        SEARCH_ANSWER_REASONING_EFFORT: 'medium',
      });
      const select = await within(region).findByRole('combobox', { name: 'Answer writer model' });
      await waitFor(() => expect(optionTexts(select)).toHaveLength(6));
      expect(optionTexts(select)).toEqual([
        'Fable 5.2 · $8/$40',
        'Opus 5.5 · $4/$20 · default',
        'Sonnet 5.5 · $2/$10',
        'Haiku 5.5 · $0.10/$0.50',
        'Opus 4.1 · $15/$75',
        'Other model ID…',
      ]);
      expect(select).toHaveValue('claude-opus-5-5');
    });

    it('lets the owner type any model id under Other model ID', async () => {
      const region = await openSearch({
        ...SETTINGS,
        SEARCH_ANSWER_PROVIDER: 'anthropic',
        SEARCH_ANSWER_MODEL: 'claude-opus-5-5',
      });
      const select = await within(region).findByRole('combobox', { name: 'Answer writer model' });
      await waitFor(() => expect(optionTexts(select)).toHaveLength(6));
      expect(within(region).queryByRole('textbox', { name: 'Answer writer model ID' })).toBeNull();
      await userEvent.selectOptions(select, 'Other model ID…');
      const box = within(region).getByRole('textbox', { name: 'Answer writer model ID' });
      await userEvent.clear(box);
      await userEvent.type(box, 'claude-next-9');
      expect(screen.getByText(/1 unsaved change/)).toBeInTheDocument();
      expect(box).toHaveValue('claude-next-9');
    });

    it('shows a stored id the catalogue does not list under Other with its id', async () => {
      const region = await openSearch({
        ...SETTINGS,
        SEARCH_ANSWER_PROVIDER: 'anthropic',
        SEARCH_ANSWER_MODEL: 'claude-private-1',
      });
      const box = await within(region).findByRole('textbox', { name: 'Answer writer model ID' });
      expect(box).toHaveValue('claude-private-1');
      expect(screen.getByText(/unsaved change/).closest('[inert]')).not.toBeNull();
    });

    it('offers Claude effort levels on an Anthropic step and OpenAI levels on OpenAI', async () => {
      const region = await openSearch({
        ...SETTINGS,
        SEARCH_ANSWER_PROVIDER: 'anthropic',
        SEARCH_ANSWER_MODEL: 'claude-sonnet-5-5',
        SEARCH_ANSWER_REASONING_EFFORT: 'medium',
      });
      const claude = within(region).getByRole('radiogroup', { name: 'Answer writer reasoning effort' });
      expect(within(claude).getAllByRole('radio').map((r) => r.textContent)).toEqual([
        'Low, thinking off',
        'Low',
        'Medium',
        'High',
        'Extra high',
        'Max',
      ]);
      const openai = within(region).getByRole('radiogroup', { name: 'Question reader reasoning effort' });
      expect(within(openai).getAllByRole('radio').map((r) => r.textContent)).toEqual([
        'None',
        'Low',
        'Medium',
        'High',
        'XHigh',
      ]);
    });

    it('switching a step to Anthropic resets its model and effort and itemises the save bar', async () => {
      const region = await openSearch();
      const group = within(region).getByRole('radiogroup', { name: 'Question reader provider' });
      await userEvent.click(within(group).getByRole('radio', { name: 'Anthropic' }));
      expect(
        await screen.findByText(saveBarMessage(/^3 unsaved changes · 1 provider, 1 model, 1 effort$/)),
      ).toBeInTheDocument();
      expect(within(region).getByRole('combobox', { name: 'Question reader model' })).toHaveValue(
        'claude-sonnet-5-5',
      );
      const effort = within(region).getByRole('radiogroup', { name: 'Question reader reasoning effort' });
      expect(within(effort).getByRole('radio', { name: 'Low, thinking off' })).toBeChecked();
    });

    it('switching an OCR step to Anthropic replaces its model list with the Claude default', async () => {
      await renderApi();
      const ocr = screen.getByRole('region', { name: 'Reading scans' });
      await userEvent.click(
        within(within(ocr).getByRole('radiogroup', { name: 'Provider' })).getByRole('radio', {
          name: 'Anthropic',
        }),
      );
      const list = await within(ocr).findByRole('list', { name: 'Models, in order items' });
      expect(within(list).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
        expect.stringContaining('Claude Sonnet 5.5'),
      ]);
      expect(within(list).queryByText('gpt-5.4-mini')).toBeNull();
    });

    it('switching a step to Ollama sets the Ollama default model and hides effort', async () => {
      const region = await openSearch();
      await within(region).findByRole('combobox', { name: 'Document checker model' });
      await userEvent.click(
        within(within(region).getByRole('radiogroup', { name: 'Document checker provider' })).getByRole(
          'radio',
          { name: 'Ollama' },
        ),
      );
      expect(await within(region).findByRole('textbox', { name: 'Document checker model' })).toHaveValue(
        'gemma3:12b',
      );
      expect(within(region).queryByRole('radiogroup', { name: 'Document checker reasoning effort' })).toBeNull();
    });

    it('switching to Anthropic and back to a step already on its defaults leaves nothing unsaved', async () => {
      const region = await openSearch({
        ...SETTINGS,
        SEARCH_PLANNER_MODEL: 'gpt-6-luna',
        SEARCH_PLANNER_REASONING_EFFORT: 'low',
      });
      const group = within(region).getByRole('radiogroup', { name: 'Question reader provider' });
      await userEvent.click(within(group).getByRole('radio', { name: 'Anthropic' }));
      await screen.findByText(/3 unsaved changes/);
      await userEvent.click(within(group).getByRole('radio', { name: 'OpenAI' }));
      await waitFor(() =>
        expect(screen.getByText(/unsaved change/).closest('[inert]')).not.toBeNull(),
      );
    });

    function savedChanges(): Record<string, string> {
      const calls = (fetch as ReturnType<typeof vi.fn>).mock.calls;
      const put = calls.find((c) => (c[1] as RequestInit | undefined)?.method === 'PUT');
      expect(put).toBeDefined();
      return (JSON.parse((put![1] as RequestInit).body as string) as { changes: Record<string, string> })
        .changes;
    }

    const STEP_PROVIDER_KEYS = [
      'OCR_PROVIDER',
      'CLASSIFY_PROVIDER',
      'SEARCH_PLANNER_PROVIDER',
      'SEARCH_JUDGE_PROVIDER',
      'SEARCH_ANSWER_PROVIDER',
    ];

    it("shows the server's resolved default for unset steps and moves them all to OpenAI on save", async () => {
      const unset = new Set(STEP_PROVIDER_KEYS);
      const defaultValues = Object.fromEntries(STEP_PROVIDER_KEYS.map((k) => [k, 'ollama']));
      await renderApi({ ...SETTINGS, LLM_PROVIDER: 'ollama' }, { defaultKeys: unset, defaultValues }, '/settings');
      const card = screen.getByRole('radiogroup', { name: 'AI provider' });
      expect(within(card).getByRole('radio', { name: 'Ollama' })).toHaveAttribute('aria-checked', 'true');
      await userEvent.click(within(card).getByRole('radio', { name: 'OpenAI' }));
      expect(screen.queryByText(/^0 unsaved changes/)).toBeNull();
      await userEvent.click(screen.getByRole('button', { name: /^save/i }));
      await waitFor(() => {
        const changes = savedChanges();
        for (const key of STEP_PROVIDER_KEYS) expect(changes[key]).toBe('openai');
      });
    });

    it('keeps an unset judge where it is shown when only the planner provider changes', async () => {
      const judgeKeys = ['SEARCH_JUDGE_PROVIDER', 'SEARCH_JUDGE_MODEL', 'SEARCH_JUDGE_REASONING_EFFORT'];
      const region = await openSearchWith(judgeKeys);
      const group = within(region).getByRole('radiogroup', { name: 'Question reader provider' });
      await userEvent.click(within(group).getByRole('radio', { name: 'Anthropic' }));
      await userEvent.click(await screen.findByRole('button', { name: /^save/i }));
      await waitFor(() =>
        expect(savedChanges()).toMatchObject({
          SEARCH_PLANNER_PROVIDER: 'anthropic',
          SEARCH_JUDGE_PROVIDER: 'openai',
          SEARCH_JUDGE_MODEL: 'gpt-6-luna',
          SEARCH_JUDGE_REASONING_EFFORT: 'none',
        }),
      );
    });

    it('leaves a judge saved on its own provider out of a planner-only save', async () => {
      const region = await openSearchWith([]);
      const group = within(region).getByRole('radiogroup', { name: 'Question reader provider' });
      await userEvent.click(within(group).getByRole('radio', { name: 'Anthropic' }));
      await userEvent.click(await screen.findByRole('button', { name: /^save/i }));
      await waitFor(() => expect(savedChanges()).not.toHaveProperty('SEARCH_JUDGE_PROVIDER'));
    });

    async function openSearchWith(defaultKeys: string[]) {
      await renderApi(
        {
          ...SETTINGS,
          SEARCH_JUDGE_MODEL: 'gpt-6-luna',
          SEARCH_JUDGE_REASONING_EFFORT: 'none',
        },
        { defaultKeys: new Set(defaultKeys) },
      );
      return screen.getByRole('region', { name: 'Answers' });
    }

    it('never offers Anthropic for embeddings, and a step switch leaves them alone', async () => {
      await renderApi();
      const indexing = screen.getByRole('region', { name: 'Search index' });
      const group = within(indexing).getByRole('radiogroup', { name: 'Provider' });
      expect(within(group).getAllByRole('radio').map((r) => r.textContent)).toEqual([
        'OpenAI',
        'Ollama',
      ]);
      const ocr = screen.getByRole('region', { name: 'Reading scans' });
      await userEvent.click(
        within(within(ocr).getByRole('radiogroup', { name: 'Provider' })).getByRole('radio', {
          name: 'Anthropic',
        }),
      );
      await screen.findByText(/unsaved change/);
      expect(within(group).getByRole('radio', { name: 'OpenAI' })).toBeChecked();
      expect(screen.getByText(saveBarMessage(/unsaved changes · 1 provider, 1 model, 1 effort/))).toBeInTheDocument();
    });

    it('names the provider now chosen in the save bar, not the one whose key was just replaced', async () => {
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string) => {
          if (url.endsWith('/api/settings/providers')) {
            return Promise.resolve(mockResponse({ status: 200, body: CATALOGUE }));
          }
          const side = sideResponse(url);
          if (side !== undefined) return Promise.resolve(side);
          const body = toSettingsBody({ ...SETTINGS, ANTHROPIC_API_KEY: '' });
          return Promise.resolve(mockResponse({ status: 200, body }));
        }),
      );
      renderScreen('/settings');
      const ai = await screen.findByRole('group', { name: 'AI provider' });
      await userEvent.click(within(ai).getByRole('button', { name: 'Replace' }));
      await waitFor(() => expect(within(ai).getByRole('radio', { name: 'Anthropic' })).toBeEnabled());
      await userEvent.click(within(ai).getByRole('radio', { name: 'Anthropic' }));
      expect(await screen.findByRole('button', { name: 'Anthropic needs an API key' })).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'OpenAI needs an API key' })).toBeNull();
    });
  });

  describe('the address for links', () => {
    it('shows empty with the Paperless address as its placeholder when not set, and saves nothing for it', async () => {
      const body = toSettingsBody(SETTINGS, {
        defaultKeys: new Set(['PAPERLESS_PUBLIC_URL']),
        defaultValues: { PAPERLESS_PUBLIC_URL: 'http://paperless:8000' },
      });
      mockFetchSequence([{ status: 200, body }]);
      renderScreen('/settings/advanced');
      const field = await screen.findByRole('textbox', { name: 'Address for links' });
      expect(field).toHaveValue('');
      expect(field).toHaveAttribute('placeholder', 'http://paperless.lan:8000');
      expect(screen.queryByText('Default', { selector: 'span' })).toBeNull();
      await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
      await userEvent.click(await screen.findByRole('button', { name: /^save/i }));
      const put = (fetch as ReturnType<typeof vi.fn>).mock.calls.find(
        (c) => (c[1] as RequestInit | undefined)?.method === 'PUT',
      );
      expect(JSON.parse(String((put?.[1] as RequestInit).body))).not.toHaveProperty('PAPERLESS_PUBLIC_URL');
    });
  });

  describe('signing out with unsaved changes', () => {
    it('holds the sign-out and asks, with Stay focused', async () => {
      mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
      renderScreen();
      await screen.findByRole('spinbutton', { name: 'Documents per answer' });
      await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
      const signOut = vi.fn();
      act(() => requestSignOut(signOut));
      const dialog = await screen.findByRole('dialog', { name: 'Sign out without saving?' });
      expect(signOut).not.toHaveBeenCalled();
      // The dialog moves focus on the next frame.
      await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Stay' })).toHaveFocus());
    });

    it('keeps the edits on Stay and signs out on Sign out', async () => {
      mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
      renderScreen();
      const topK = await screen.findByRole('spinbutton', { name: 'Documents per answer' });
      await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
      const signOut = vi.fn();
      act(() => requestSignOut(signOut));
      await userEvent.click(await screen.findByRole('button', { name: 'Stay' }));
      expect(signOut).not.toHaveBeenCalled();
      expect(topK).toHaveValue(11);
      act(() => requestSignOut(signOut));
      await userEvent.click(await screen.findByRole('button', { name: 'Sign out' }));
      expect(signOut).toHaveBeenCalledTimes(1);
    });

    it('lets a sign-out straight through when nothing is unsaved', async () => {
      mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
      renderScreen();
      await screen.findByRole('spinbutton', { name: 'Documents per answer' });
      const signOut = vi.fn();
      act(() => requestSignOut(signOut));
      expect(signOut).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });

  describe('a cleared key', () => {
    /** The server's answer for a secret someone emptied: stored in the database, with no value. */
    function withClearedOpenAiKey() {
      const body = toSettingsBody(SETTINGS);
      body.settings = body.settings.map((item) =>
        item.key === 'OPENAI_API_KEY' ? { ...item, value: null, source: 'database', default_value: null } : item,
      );
      return body;
    }

    it('reads as not set, with nothing to replace, and its connection as not configured', async () => {
      mockFetchSequence([{ status: 200, body: withClearedOpenAiKey() }]);
      renderScreen();
      const card = await screen.findByRole('group', { name: 'OpenAI' });
      const key = within(card).getByLabelText('OpenAI API key');
      expect(key).toHaveValue('');
      expect(key).toHaveAttribute('placeholder', 'Not set');
      expect(within(card).queryByRole('button', { name: 'Replace' })).toBeNull();
      expect(connectionStatus('OpenAI')).toHaveTextContent('No API key yet');
    });

    it('stops a save while steps still run on that provider, and leads to the key', async () => {
      mockFetchSequence([{ status: 200, body: withClearedOpenAiKey() }]);
      renderScreen();
      await screen.findByRole('spinbutton', { name: 'Documents per answer' });
      await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
      await userEvent.click(screen.getByRole('button', { name: /^save/i }));
      const puts = (fetch as ReturnType<typeof vi.fn>).mock.calls.filter(
        (c) => (c[1] as RequestInit | undefined)?.method === 'PUT',
      );
      expect(puts).toHaveLength(0);
      await userEvent.click(screen.getByRole('button', { name: 'OpenAI needs an API key' }));
      expect(screen.getByLabelText('OpenAI API key')).toHaveFocus();
    });

    it('leads from Connections to the key under Advanced when only search indexing needs it', async () => {
      const body = withClearedOpenAiKey();
      body.settings = body.settings.map((item) =>
        item.key.endsWith('_PROVIDER') && item.key !== 'EMBEDDING_PROVIDER' ? { ...item, value: 'anthropic' } : item,
      );
      body.settings.push({ ...body.settings[0]!, key: 'ANTHROPIC_API_KEY', value: '********', is_secret: true });
      mockFetchSequence([{ status: 200, body }]);
      const router = renderScreen('/settings');
      const address = await screen.findByRole('textbox', { name: 'Address' });
      expect(screen.queryByLabelText('OpenAI API key')).toBeNull();
      await userEvent.type(address, '/x');
      await userEvent.click(screen.getByRole('button', { name: 'OpenAI needs an API key' }));
      await waitFor(() => expect(screen.getByLabelText('OpenAI API key')).toHaveFocus());
      expect(router.state.location.pathname).toBe('/settings/advanced');
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });

  it.each([
    [404, false],
    [500, true],
  ])('a setup check answered with %i keeps the setup card: %s', async (status, shown) => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    (fetch as ReturnType<typeof vi.fn>).mockImplementation((url: string) =>
      Promise.resolve(
        url.endsWith('/api/setup/readiness')
          ? mockResponse({ status, body: { detail: 'Not found' } })
          : (sideResponse(url) ?? mockResponse({ status: 200, body: toSettingsBody(SETTINGS) })),
      ),
    );
    const client = newClient();
    renderScreen('/settings', client);
    await screen.findByRole('group', { name: 'Paperless' });
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(screen.queryByRole('heading', { name: 'Setup' }) !== null).toBe(shown);
  });

  it('says plainly that the setup could not be checked, never the server detail', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    (fetch as ReturnType<typeof vi.fn>).mockImplementation((url: string) =>
      Promise.resolve(
        url.endsWith('/api/setup/readiness')
          ? mockResponse({ status: 500, body: { detail: 'boom' } })
          : (sideResponse(url) ?? mockResponse({ status: 200, body: toSettingsBody(SETTINGS) })),
      ),
    );
    renderScreen('/settings');
    expect(await screen.findByText(/could not check the setup/i)).toBeInTheDocument();
    expect(screen.queryByText(/boom/)).not.toBeInTheDocument();
  });

  it('offers Continue setup while something is left, which opens the setup wizard', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    (fetch as ReturnType<typeof vi.fn>).mockImplementation((url: string) =>
      Promise.resolve(
        url.endsWith('/api/setup/readiness')
          ? mockResponse({
              status: 200,
              body: {
                ready: false,
                missing: [],
                items: [{ key: 'pipeline_tags', ok: false, message: 'Create the OCR queue tag in Paperless.' }],
              },
            })
          : (sideResponse(url) ?? mockResponse({ status: 200, body: toSettingsBody(SETTINGS) })),
      ),
    );
    renderScreen('/settings');
    await userEvent.click(await screen.findByRole('link', { name: 'Continue setup' }));
    expect(await screen.findByText('Setup wizard')).toBeInTheDocument();
  });

  it('shows the first sync as progress, not a thing left to set up', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    (fetch as ReturnType<typeof vi.fn>).mockImplementation((url: string) =>
      Promise.resolve(
        url.endsWith('/api/setup/readiness')
          ? mockResponse({
              status: 200,
              body: {
                ready: false,
                missing: [],
                items: [
                  { key: 'admin', ok: true, message: 'An admin account exists.' },
                  { key: 'index_built', ok: false, message: 'The indexer has not finished its first sync yet.' },
                  { key: 'embeddings_ready', ok: false, message: 'Embeddings are made during the first sync.' },
                ],
              },
            })
          : (sideResponse(url) ?? mockResponse({ status: 200, body: toSettingsBody(SETTINGS) })),
      ),
    );
    renderScreen('/settings');
    await screen.findByText('Everything is set up. First sync running.');
    expect(screen.queryByRole('link', { name: 'Continue setup' })).not.toBeInTheDocument();
    expect(screen.getAllByText(/In progress:/, { selector: 'span' })).toHaveLength(2);
  });

  it('says nothing about the setup once everything is set up', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    const client = newClient();
    renderScreen('/settings', client);
    await screen.findByRole('group', { name: 'Paperless' });
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(screen.queryByRole('heading', { name: 'Setup' })).not.toBeInTheDocument();
    expect(screen.queryByText(/set up/)).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Continue setup' })).not.toBeInTheDocument();
  });

  it('lists what is left to set up first, and the passed checks only on request', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    (fetch as ReturnType<typeof vi.fn>).mockImplementation((url: string) =>
      Promise.resolve(
        url.endsWith('/api/setup/readiness')
          ? mockResponse({
              status: 200,
              body: {
                ready: false,
                missing: [],
                items: [
                  { key: 'admin', ok: true, message: 'An admin account exists.' },
                  { key: 'pipeline_tags', ok: false, message: 'Create the OCR queue tag in Paperless.' },
                ],
              },
            })
          : (sideResponse(url) ?? mockResponse({ status: 200, body: toSettingsBody(SETTINGS) })),
      ),
    );
    renderScreen('/settings');
    const checks = await screen.findByRole('list', { name: 'Setup checks' });
    expect(screen.getByText('1 thing left to set up.')).toBeInTheDocument();
    expect(within(checks).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'To do: Create the OCR queue tag in Paperless.',
    ]);
    await userEvent.click(screen.getByRole('button', { name: 'Show passed checks' }));
    expect(within(checks).getAllByRole('listitem')).toHaveLength(2);
  });
});
