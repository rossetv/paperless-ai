import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { SettingsScreen } from './SettingsScreen';
import { requestSignOut } from '../signOutGuard';
import { CATALOGUE } from '../AiPage/__fixtures__/catalogue';
import { SETTINGS_PAGES, pageKeys } from '../fieldModel';

// A complete settings payload — every key the field model references.
const SETTINGS = {
  PAPERLESS_URL: 'http://paperless.lan:8000',
  PAPERLESS_PUBLIC_URL: 'http://paperless.lan:8000',
  PAPERLESS_TOKEN: '********',
  LLM_PROVIDER: 'openai',
  OCR_PROVIDER: 'openai',
  CLASSIFY_PROVIDER: 'openai',
  SEARCH_PLANNER_PROVIDER: 'openai',
  SEARCH_NOTES_PROVIDER: 'openai',
  SEARCH_READER_PROVIDER: 'openai',
  SEARCH_ANSWER_PROVIDER: 'openai',
  OPENAI_API_KEY: '********',
  OLLAMA_BASE_URL: 'http://ollama.lan:11434/v1/',
  OCR_MODELS: ['gpt-5.4-mini', 'gpt-5.4'],
  OCR_REASONING_EFFORT: 'low',
  CLASSIFY_MODELS: ['gpt-5.4-mini', 'gpt-5.4'],
  CLASSIFY_REASONING_EFFORT: 'low',
  SEARCH_TOP_K: 10,
  SEARCH_MAX_REFINEMENTS: 1,
  SEARCH_LOOKUP_CANDIDATES: 50,
  SEARCH_LOOKUP_READ_TOKENS: 48_000,
  SEARCH_PLANNER_MODEL: 'gpt-5.4-mini',
  SEARCH_PLANNER_REASONING_EFFORT: 'low',
  SEARCH_ANSWER_MODEL: 'gpt-5.4',
  SEARCH_ANSWER_REASONING_EFFORT: 'medium',
  SEARCH_NOTES_MODEL: 'gpt-6-luna',
  SEARCH_READER_MODEL: 'gpt-5.4',
  SEARCH_MAX_CONCURRENT: 4,
  SEARCH_SESSION_TTL: 604800,
  SEARCH_SERVER_HOST: '0.0.0.0',
  SEARCH_SERVER_PORT: 8080,
  SEARCH_IDENTITY_AWARE: true,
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
  ALLOW_INSECURE_HTTP: false,
  OPENAI_FLEX_TIER: false,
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

const TAGS = [
  { id: 443, name: 'ai-ocr', document_count: 3 },
  { id: 444, name: 'ai-processed', document_count: 120 },
  { id: 552, name: 'ai-error', document_count: 1 },
];

const READY = { ready: true, missing: [], items: [{ key: 'admin', ok: true, message: 'An admin account exists.' }] };
const ADMIN = { user: { id: 1, username: 'admin', display_name: 'Admin', email: '', role: 'admin' } };

/**
 * The requests made beside the settings themselves (the catalogue, the setup checklist and the
 * signed-in user), answered here so they never use up a queued settings response.
 */
function sideResponse(url: string): object | undefined {
  if (url.endsWith('/api/settings/providers')) return mockResponse({ status: 404, body: null });
  if (url.endsWith('/api/index/status')) return mockResponse({ status: 200, body: { health: 'ok', daemons: [] } });
  if (url.endsWith('/api/tags')) return mockResponse({ status: 200, body: TAGS });
  if (url.endsWith('/api/users')) return mockResponse({ status: 200, body: { users: [] } });
  if (url.endsWith('/api/api-keys')) return mockResponse({ status: 200, body: { keys: [] } });
  if (url.endsWith('/api/settings/test-connection')) return mockResponse({ status: 200, body: { ok: true, document_count: 0, detail: 'Connected.' } });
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

const PAGES = ['/settings', '/settings/paperless', '/settings/ai', '/settings/reading', '/settings/sorting', '/settings/search', '/settings/system'];

function renderScreen(path = '/settings/search', client = newClient()) {
  // useBlocker needs a data router; /library stands in for any other in-app page.
  const router = createMemoryRouter(
    [
      ...PAGES.map((page) => ({ path: page, element: <SettingsScreen /> })),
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

  it('opens on an overview of each part, with every settings page beside it', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen('/settings');
    expect(await screen.findByRole('heading', { level: 1, name: 'Overview' })).toBeInTheDocument();
    const places = await screen.findByRole('navigation', { name: 'Settings sections' });
    expect(within(places).getAllByRole('link').map((link) => link.textContent)).toEqual([
      'Overview', 'Paperless', 'AI', 'Reading scans', 'Sorting and tagging', 'Search and answers', 'Your account', 'Users', 'API keys', 'Index', 'System',
    ]);
    const status = screen.getByRole('group', { name: 'Status' });
    expect(within(status).getByRole('link', { name: /^AI/ })).toHaveAttribute('href', '/settings/ai');
    expect(within(status).getByRole('link', { name: /^Index/ })).toHaveAttribute('href', '/index');
    const people = within(status).getByRole('link', { name: /^People/ });
    expect(people).toHaveAttribute('href', '/settings/users');
    await waitFor(() => expect(people).toHaveTextContent('0 people · 0 API keys'));
  });

  it('on a phone opens on the list of places, each with its state, and no overview', async () => {
    window.matchMedia = vi.fn((query: string) => ({
      matches: query.includes('700px'),
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    })) as unknown as typeof window.matchMedia;
    try {
      mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
      renderScreen('/settings');
      expect(await screen.findByRole('heading', { level: 1, name: 'Settings' })).toBeInTheDocument();
      expect(screen.queryByRole('group', { name: 'Status' })).toBeNull();
      const documents = await screen.findByRole('region', { name: 'Documents' });
      expect(within(documents).getAllByRole('link').map((link) => link.textContent)).toEqual([
        'Reading scansgpt-5.4-mini',
        'Sorting and taggingUp to 5 tags',
        'Search and answers10 documents per answer',
      ]);
      expect(within(screen.getByRole('region', { name: 'Connections' })).getByRole('link', { name: /^AI/ })).toHaveTextContent('OpenAI for everything');
      expect(within(screen.getByRole('region', { name: 'System' })).getByRole('link', { name: /^System/ })).toHaveTextContent('Logs: Info');
      const people = screen.getByRole('region', { name: 'People' });
      await waitFor(() =>
        expect(within(people).getAllByRole('link').map((link) => link.textContent)).toEqual(['Your account', 'Users0 people', 'API keys0 keys']),
      );
    } finally {
      // @ts-expect-error jsdom has no matchMedia of its own
      delete window.matchMedia;
    }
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
    renderScreen('/settings/search', client);
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await client.invalidateQueries();
    await waitFor(() =>
      expect(client.getQueryCache().findAll().some((q) => q.state.status === 'error')).toBe(true),
    );
    expect(screen.queryByText(/could not load/i)).not.toBeInTheDocument();
    expect(screen.getByRole('spinbutton', { name: 'Documents per answer' })).toBeInTheDocument();
  });

  it('binds a field to its fetched value', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    expect(await screen.findByRole('spinbutton', { name: 'Documents per answer' })).toHaveValue(10);
  });

  it('shows no unsaved-changes count and a hidden SaveBar initially', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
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
    expect(screen.getByRole('heading', { level: 1, name: 'Search and answers' })).toHaveFocus();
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
    const heading = screen.getByRole('heading', { level: 1, name: 'Search and answers' });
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
    expect(screen.getByRole('heading', { level: 1, name: 'Search and answers' })).toHaveFocus();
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

  it('saves nothing while a number is out of its range, and takes the person to it', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    await userEvent.click(await screen.findByRole('button', { name: 'Increase Documents per answer' }));
    const closest = screen.getByRole('spinbutton', { name: 'Closest match needed' });
    await userEvent.clear(closest);
    await userEvent.type(closest, '5');
    (document.activeElement as HTMLElement | null)?.blur();
    expect(screen.queryByRole('button', { name: /^save/i })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Fix number' }));
    expect((fetch as ReturnType<typeof vi.fn>).mock.calls.some((c) => (c[1] as RequestInit | undefined)?.method === 'PUT')).toBe(false);
    await waitFor(() => expect(closest).toHaveFocus());
    await userEvent.clear(closest);
    await userEvent.type(closest, '0.5');
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    await waitFor(() =>
      expect((fetch as ReturnType<typeof vi.fn>).mock.calls.some((c) => (c[1] as RequestInit | undefined)?.method === 'PUT')).toBe(true),
    );
  });

  it('refuses a number of documents per answer far past any sane count, saying the range', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen('/settings/search');
    const topK = await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    await userEvent.clear(topK);
    await userEvent.type(topK, '9999');
    expect(topK).toHaveAccessibleDescription(/from 1 to 100/);
    expect(screen.queryByRole('button', { name: /^save/i })).toBeNull();
  });

  it('never saves a number typed out of range from another page, and leads back to it', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    const router = renderScreen();
    const closest = await screen.findByRole('spinbutton', { name: 'Closest match needed' });
    await userEvent.clear(closest);
    await userEvent.type(closest, '1.5');
    await act(() => router.navigate('/settings/reading'));
    await screen.findByRole('spinbutton', { name: 'Scan resolution' });
    expect(screen.getByText(saveBarMessage(/^Number out of range$/))).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^save/i })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Fix number' }));
    expect(router.state.location.pathname).toBe('/settings/search');
    const back = await screen.findByRole('spinbutton', { name: 'Closest match needed' });
    await waitFor(() => expect(back).toHaveFocus());
    expect(back).toHaveValue(1.5);
    expect(back).toHaveAttribute('aria-invalid', 'true');
    expect((fetch as ReturnType<typeof vi.fn>).mock.calls.some((c) => (c[1] as RequestInit | undefined)?.method === 'PUT')).toBe(false);
  });

  it('opens the folded More to reach a number out of range', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    renderScreen();
    const good = await screen.findByRole('spinbutton', { name: 'Good match from', hidden: true });
    fireEvent.change(good, { target: { value: '5' } });
    const more = good.closest('details');
    expect(more).not.toBeNull();
    expect(more).not.toHaveAttribute('open');
    await userEvent.click(screen.getByRole('button', { name: 'Fix number' }));
    expect(more).toHaveAttribute('open');
    await waitFor(() => expect(good).toHaveFocus());
  });

  it('asks before leaving while a number is out of range', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    const router = renderScreen();
    const closest = await screen.findByRole('spinbutton', { name: 'Closest match needed' });
    fireEvent.change(closest, { target: { value: '5' } });
    await act(() => router.navigate('/library'));
    expect(await screen.findByRole('dialog', { name: 'Leave without saving?' })).toBeInTheDocument();
  });

  it('Discard clears a number typed out of range, so leaving no longer asks', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    const router = renderScreen();
    const closest = await screen.findByRole('spinbutton', { name: 'Closest match needed' });
    fireEvent.change(closest, { target: { value: '5' } });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
    await userEvent.click(screen.getByRole('button', { name: /discard/i }));
    expect(closest).toHaveValue(0.6);
    expect(closest).not.toHaveAttribute('aria-invalid');
    await act(() => router.navigate('/library'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/library');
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
      expect(router.state.location.pathname).toBe('/settings/search');
    });

    it('keeps the edits and the place on Stay, and on Escape', async () => {
      mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
      const router = renderScreen();
      const topK = await editTopK();
      await act(() => router.navigate('/library'));
      await userEvent.click(await screen.findByRole('button', { name: 'Stay' }));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(router.state.location.pathname).toBe('/settings/search');
      expect(topK).toHaveValue(11);
      await act(() => router.navigate('/library'));
      await screen.findByRole('dialog');
      await userEvent.keyboard('{Escape}');
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(router.state.location.pathname).toBe('/settings/search');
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

    it('never asks when moving to another settings page, and keeps the edits made on each', async () => {
      mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
      const router = renderScreen('/settings/reading');
      await userEvent.click(await screen.findByRole('button', { name: 'Increase Scan resolution' }));
      await act(() => router.navigate('/settings/ai'));
      expect(await screen.findByRole('heading', { level: 1, name: 'AI' })).toBeInTheDocument();
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      await userEvent.click(screen.getByRole('switch', { name: 'Cheaper, slower processing' }));
      expect(screen.getByText(/2 unsaved changes/)).toBeInTheDocument();
      await act(() => router.navigate('/settings/reading'));
      expect(await screen.findByRole('spinbutton', { name: 'Scan resolution' })).toHaveValue(301);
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
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
    expect(screen.getByText('Default')).toBeInTheDocument();
  });

  it('shows a default badge on a saved key whose value is its default', async () => {
    const body = toSettingsBody(SETTINGS);
    body.settings = body.settings.map((item) =>
      item.key === 'SEARCH_TOP_K' ? { ...item, value: '10', default_value: '10' } : item,
    );
    mockFetchSequence([{ status: 200, body }]);
    renderScreen();
    await screen.findByRole('spinbutton', { name: 'Documents per answer' });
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

  describe('the AI page', () => {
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
          // A Claude key is stored, so moving a job to Anthropic can be saved.
          const body = toSettingsBody({ ANTHROPIC_API_KEY: '********', ...settings }, opts);
          return Promise.resolve(mockResponse({ status: 200, body }));
        }),
      );
    }

    /** Renders a page and waits for settings and the catalogue to land. */
    async function renderApi(
      settings: Record<string, unknown> = SETTINGS,
      opts: Parameters<typeof toSettingsBody>[1] = {},
      path = '/settings/ai',
    ) {
      mockApi(settings, opts);
      const client = newClient();
      const router = renderScreen(path, client);
      await screen.findByRole('heading', { level: 1 });
      await waitFor(() => expect(client.isFetching()).toBe(0));
      return router;
    }

    /** Opens a job's editor by its row and returns the row. */
    async function openJob(name: string): Promise<HTMLElement> {
      const head = await screen.findByRole('button', { name: new RegExp(`^${name}`) });
      if (head.getAttribute('aria-expanded') !== 'true') await userEvent.click(head);
      return head.parentElement as HTMLElement;
    }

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
      'SEARCH_NOTES_PROVIDER',
      'SEARCH_READER_PROVIDER',
      'SEARCH_ANSWER_PROVIDER',
    ];

    const optionTexts = (select: HTMLElement): string[] =>
      within(select)
        .getAllByRole('option')
        .map((o) => o.textContent ?? '');

    it('is the only page with a provider, model or thinking choice', async () => {
      const router = await renderApi();
      expect(screen.getAllByRole('radiogroup', { name: /provider/i }).length).toBeGreaterThan(0);
      for (const path of ['/settings', '/settings/paperless', '/settings/reading', '/settings/sorting', '/settings/search', '/settings/system']) {
        await act(() => router.navigate(path));
        await screen.findByRole('heading', { level: 1 });
        expect(screen.queryByRole('radiogroup', { name: /provider|thinking/i })).toBeNull();
        expect(screen.queryByRole('combobox', { name: /model/i })).toBeNull();
      }
    });

    it('names the model a page runs on, and its Change opens that job on the AI page', async () => {
      const router = await renderApi(SETTINGS, {}, '/settings/reading');
      const change = screen.getByRole('link', { name: /^AI model/ });
      expect(change).toHaveTextContent('AI model OpenAI gpt-5.4-mini 1 backup · Thinking low');
      await userEvent.click(change);
      expect(router.state.location.pathname).toBe('/settings/ai');
      expect(await screen.findByRole('button', { name: /^Reading scans/ })).toHaveAttribute('aria-expanded', 'true');
      expect(screen.getByRole('button', { name: /^Sorting and tagging/ })).toHaveAttribute('aria-expanded', 'false');
    });

    it('locks the provider switches and says why when the catalogue cannot load', async () => {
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
      renderScreen('/settings/ai', newClient());
      const ocr = await openJob('Reading scans');
      await waitFor(() => expect(within(ocr).getByText(/list of models failed to load/)).toBeInTheDocument());
      const anthropic = within(ocr).getByRole('radio', { name: 'Anthropic' });
      expect(anthropic).toBeDisabled();
      await userEvent.click(anthropic);
      expect(screen.getByText(/^0 unsaved changes/)).toBeInTheDocument();
      expect(within(screen.getByRole('radiogroup', { name: 'Provider for every job' })).getByRole('radio', { name: 'Anthropic' })).toBeDisabled();
    });

    it('moves a job to Anthropic at its recommended model and thinking, and itemises the save bar', async () => {
      await renderApi();
      const ocr = await openJob('Reading scans');
      await userEvent.click(within(ocr).getByRole('radio', { name: 'Anthropic' }));
      expect(
        await screen.findByText(saveBarMessage(/^2 unsaved changes · 1 provider, 1 model$/)),
      ).toBeInTheDocument();
      expect(within(ocr).getByRole('combobox', { name: 'Reading scans model' })).toHaveValue('claude-sonnet-5-5');
      expect(within(ocr).queryByRole('combobox', { name: /backup/ })).toBeNull();
      expect(within(ocr).getByRole('combobox', { name: 'Reading scans thinking' })).toHaveValue('low');
      expect(screen.getByRole('button', { name: /^Reading scans/ })).toHaveTextContent('Reading scans Anthropic Claude Sonnet 5.5 · Thinking low');
    });

    it('counts a model id still being typed as unsaved, and Save takes it while its box keeps the focus', async () => {
      await renderApi();
      const ocr = await openJob('Reading scans');
      await userEvent.selectOptions(within(ocr).getByRole('combobox', { name: 'Reading scans backup 1' }), '__other__');
      const box = within(ocr).getByRole('textbox', { name: 'Reading scans backup 1, model ID' });
      await userEvent.clear(box);
      await userEvent.type(box, 'my-model');
      expect(await screen.findByText(/unsaved change/)).toBeInTheDocument();
      expect(box).toHaveFocus();
      // A tap on Save that leaves the focus in the box, as a phone's browser may.
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
      await waitFor(() => expect(savedChanges()['OCR_MODELS']).toMatch(/^gpt-5\.4-mini, ?my-model$/));
    });

    it('a backup whose id is cleared blocks Save, saying so, and Discard leaves nothing unsaved', async () => {
      await renderApi();
      const ocr = await openJob('Reading scans');
      await userEvent.selectOptions(within(ocr).getByRole('combobox', { name: 'Reading scans backup 1' }), '__other__');
      await userEvent.clear(within(ocr).getByRole('textbox', { name: 'Reading scans backup 1, model ID' }));
      expect(within(ocr).getByText('Enter a model id, or remove this backup.')).toBeInTheDocument();
      expect(await screen.findByText('Model id missing')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Save' })).toBeNull();
      await userEvent.click(screen.getByRole('button', { name: 'Fix model' }));
      await waitFor(() => expect(within(ocr).getByRole('textbox', { name: 'Reading scans backup 1, model ID' })).toHaveFocus());
      await userEvent.click(screen.getByRole('button', { name: 'Discard' }));
      expect(within(ocr).queryByText('Enter a model id, or remove this backup.')).toBeNull();
      // The bar may still be on its way out; it no longer counts anything.
      const left = screen.queryByText(/unsaved change|Model id missing/);
      if (left !== null) expect(left.closest('[inert]')).not.toBeNull();
      expect((fetch as ReturnType<typeof vi.fn>).mock.calls.some((c) => (c[1] as RequestInit | undefined)?.method === 'PUT')).toBe(false);
    });

    it('Fix model finds the empty backup after its job has been closed and opened again', async () => {
      await renderApi();
      let ocr = await openJob('Reading scans');
      await userEvent.selectOptions(within(ocr).getByRole('combobox', { name: 'Reading scans backup 1' }), '__other__');
      await userEvent.clear(within(ocr).getByRole('textbox', { name: 'Reading scans backup 1, model ID' }));
      const head = screen.getByRole('button', { name: /^Reading scans/ });
      await userEvent.click(head);
      await waitFor(() => expect(head).toHaveAttribute('aria-expanded', 'false'));
      ocr = await openJob('Reading scans');
      await userEvent.click(screen.getByRole('button', { name: 'Fix model' }));
      await waitFor(() => expect(within(ocr).getByRole('combobox', { name: 'Reading scans backup 1' })).toHaveFocus());
    });

    it('never locks Ollama: choosing it with no address opens the address and holds the save', async () => {
      await renderApi({ ...SETTINGS, OLLAMA_BASE_URL: '' });
      const ocr = await openJob('Reading scans');
      await userEvent.click(within(ocr).getByRole('radio', { name: 'Ollama' }));
      const ollama = screen.getByRole('region', { name: 'Ollama' });
      await waitFor(() => expect(within(ollama).getByRole('textbox', { name: 'Address' })).toHaveFocus());
      expect(screen.queryByRole('button', { name: /^save/i })).toBeNull();
      expect(screen.getByText('Ollama needs an address')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Add address' })).toBeInTheDocument();
      await userEvent.type(within(ollama).getByRole('textbox', { name: 'Address' }), 'http://ollama.lan:11434/v1/');
      expect(screen.queryByText('Ollama needs an address')).toBeNull();
      expect(screen.getByRole('button', { name: /^save/i })).toBeInTheDocument();
    });

    it('offers one picker for every job: current models first with prices, the recommended one marked, then Other', async () => {
      await renderApi({
        ...SETTINGS,
        SEARCH_ANSWER_PROVIDER: 'anthropic',
        SEARCH_ANSWER_MODEL: 'claude-opus-5-5',
        SEARCH_ANSWER_REASONING_EFFORT: 'medium',
      });
      const answer = await openJob('Writing answers');
      const select = within(answer).getByRole('combobox', { name: 'Writing answers model' });
      expect(optionTexts(select)).toEqual([
        'Opus 5.5 · $4 / $20 · recommended',
        'Sonnet 5.5 · $2 / $10',
        'Haiku 5.5 · $1 / $5',
        'Claude 3 Old',
        'Other model…',
      ]);
      expect(select).toHaveValue('claude-opus-5-5');
      const ollama = await openJob('Understanding questions');
      await userEvent.click(within(ollama).getByRole('radio', { name: 'Ollama' }));
      // An Ollama that lists nothing: the id is typed.
      expect(within(ollama).getByRole('textbox', { name: 'Understanding questions model' })).toHaveValue('gemma3:27b');
    });

    it('lets the owner type any model id under Other model', async () => {
      await renderApi({ ...SETTINGS, SEARCH_ANSWER_PROVIDER: 'anthropic', SEARCH_ANSWER_MODEL: 'claude-opus-5-5' });
      const answer = await openJob('Writing answers');
      expect(within(answer).queryByRole('textbox', { name: 'Writing answers model, model ID' })).toBeNull();
      await userEvent.selectOptions(within(answer).getByRole('combobox', { name: 'Writing answers model' }), 'Other model…');
      const box = within(answer).getByRole('textbox', { name: 'Writing answers model, model ID' });
      await userEvent.clear(box);
      await userEvent.type(box, 'claude-next-9');
      expect(screen.getByText(/1 unsaved change/)).toBeInTheDocument();
      expect(box).toHaveValue('claude-next-9');
    });

    it('shows a stored id the catalogue does not list under Other, unchanged', async () => {
      await renderApi({ ...SETTINGS, SEARCH_ANSWER_PROVIDER: 'anthropic', SEARCH_ANSWER_MODEL: 'claude-private-1' });
      const answer = await openJob('Writing answers');
      expect(within(answer).getByRole('textbox', { name: 'Writing answers model, model ID' })).toHaveValue('claude-private-1');
      expect(screen.getByText(/unsaved change/).closest('[inert]')).not.toBeNull();
    });

    it('offers Claude thinking on Anthropic, OpenAI levels on OpenAI, and none on Ollama', async () => {
      await renderApi({
        ...SETTINGS,
        SEARCH_ANSWER_PROVIDER: 'anthropic',
        SEARCH_ANSWER_MODEL: 'claude-sonnet-5-5',
        SEARCH_ANSWER_REASONING_EFFORT: 'medium',
        SEARCH_NOTES_PROVIDER: 'ollama',
        SEARCH_NOTES_MODEL: 'gemma3:12b',
      });
      // A dropdown, so six levels fit a phone as well as a wide screen.
      const claude = within(await openJob('Writing answers')).getByRole('combobox', { name: 'Writing answers thinking' });
      expect(within(claude).getAllByRole('option').map((o) => o.textContent)).toEqual(['Off', 'Low', 'Medium', 'High', 'Extra high', 'Max']);
      expect(claude).toHaveValue('medium');
      const openai = within(await openJob('Understanding questions')).getByRole('combobox', { name: 'Understanding questions thinking' });
      expect(within(openai).getAllByRole('option').map((o) => o.textContent)).toEqual(['Off', 'Low', 'Medium', 'High', 'Extra high']);
      expect(within(await openJob('Noting documents')).queryByRole('combobox', { name: /thinking/ })).toBeNull();
    });

    it('shows the saved search index width, and says when the model makes another', async () => {
      await renderApi({ ...SETTINGS, EMBEDDING_DIMENSIONS: 64 });
      expect(screen.getByRole('button', { name: /^Search index/ })).toHaveTextContent('64 dimensions');
      const index = await openJob('Search index');
      expect(within(index).getByRole('spinbutton', { name: 'Search index dimensions' })).toHaveValue(64);
      expect(within(index).getByText(/1,536/)).toBeInTheDocument();
    });

    it('reopens a folded job editor to reach a number out of range', async () => {
      await renderApi({ ...SETTINGS, EMBEDDING_DIMENSIONS: 64 });
      const index = await openJob('Search index');
      fireEvent.change(within(index).getByRole('spinbutton', { name: 'Search index dimensions' }), { target: { value: '0' } });
      await userEvent.click(within(index).getByRole('button', { name: /^Search index/ }));
      expect(within(index).queryByRole('spinbutton', { name: 'Search index dimensions' })).toBeNull();
      await userEvent.click(screen.getByRole('button', { name: 'Fix number' }));
      const width = await within(index).findByRole('spinbutton', { name: 'Search index dimensions' });
      await waitFor(() => expect(width).toHaveFocus());
      expect(width).toHaveAttribute('aria-invalid', 'true');
    });

    it('marks the search index for re-indexing only once a change to it is pending', async () => {
      await renderApi();
      const head = screen.getByRole('button', { name: /^Search index/ });
      expect(head).not.toHaveTextContent('Re-indexes on save');
      await userEvent.click(within(await openJob('Search index')).getByRole('radio', { name: 'Ollama' }));
      expect(head).toHaveTextContent('Re-indexes on save');
    });

    it('keeps the key rows where they are while a job moves to another provider', async () => {
      await renderApi();
      const order = (): string[] => screen.getAllByRole('region').map((r) => r.id).filter((id) => id.startsWith('key-'));
      const before = order();
      await userEvent.click(within(await openJob('Search index')).getByRole('radio', { name: 'Ollama' }));
      expect(screen.getByRole('region', { name: 'Ollama' })).toHaveTextContent('Used for: search index');
      expect(order()).toEqual(before);
    });

    it('names each question job a provider runs when they are split', async () => {
      await renderApi({ ...SETTINGS, SEARCH_ANSWER_PROVIDER: 'anthropic', SEARCH_ANSWER_MODEL: 'claude-opus-5-5' });
      expect(within(screen.getByRole('region', { name: 'OpenAI' })).getByText(/^Used for:/)).toHaveTextContent(
        'Used for: reading scans, sorting, understanding questions, noting documents, reading documents, search index',
      );
      expect(within(screen.getByRole('region', { name: 'Anthropic' })).getByText(/^Used for:/)).toHaveTextContent('Used for: writing answers');
    });

    it('leaves nothing unsaved after moving a job away and back to the same models', async () => {
      await renderApi({ ...SETTINGS, SEARCH_PLANNER_MODEL: 'gpt-6.1-terra', SEARCH_PLANNER_REASONING_EFFORT: 'medium' });
      const planner = await openJob('Understanding questions');
      await userEvent.click(within(planner).getByRole('radio', { name: 'Anthropic' }));
      await screen.findByText(/2 unsaved changes/);
      await userEvent.click(within(planner).getByRole('radio', { name: 'OpenAI' }));
      await waitFor(() => expect(screen.getByText(/unsaved change/).closest('[inert]')).not.toBeNull());
    });

    it('moves every job, and LLM_PROVIDER, with the one switch, and shows a mix as no choice', async () => {
      const unset = new Set(STEP_PROVIDER_KEYS);
      const defaultValues = Object.fromEntries(STEP_PROVIDER_KEYS.map((k) => [k, 'ollama']));
      await renderApi({ ...SETTINGS, LLM_PROVIDER: 'ollama' }, { defaultKeys: unset, defaultValues });
      const all = screen.getByRole('radiogroup', { name: 'Provider for every job' });
      expect(within(all).getByRole('radio', { name: 'Ollama' })).toHaveAttribute('aria-checked', 'true');
      await userEvent.click(within(all).getByRole('radio', { name: 'OpenAI' }));
      // The table of what changes stays folded while the switch is unsaved.
      expect(screen.getByText('What changes for each job').closest('details')).not.toHaveAttribute('open');
      await userEvent.click(screen.getByRole('button', { name: /^save/i }));
      await waitFor(() => {
        const changes = savedChanges();
        for (const key of STEP_PROVIDER_KEYS) expect(changes[key]).toBe('openai');
        expect(changes['LLM_PROVIDER']).toBe('openai');
        expect(changes).not.toHaveProperty('EMBEDDING_PROVIDER');
      });
    });

    it('leaves nothing unsaved after switching every job away and back', async () => {
      // Every job saved on Anthropic at its recommended models, with LLM_PROVIDER left behind on OpenAI.
      await renderApi({
        ...SETTINGS,
        LLM_PROVIDER: 'openai',
        OCR_PROVIDER: 'anthropic',
        OCR_MODELS: ['claude-sonnet-5-5'],
        CLASSIFY_PROVIDER: 'anthropic',
        CLASSIFY_MODELS: ['claude-sonnet-5-5'],
        SEARCH_PLANNER_PROVIDER: 'anthropic',
        SEARCH_PLANNER_MODEL: 'claude-sonnet-5-5',
        SEARCH_PLANNER_REASONING_EFFORT: 'medium',
        SEARCH_NOTES_PROVIDER: 'anthropic',
        SEARCH_NOTES_MODEL: 'claude-haiku-5-5',
        SEARCH_READER_PROVIDER: 'anthropic',
        SEARCH_READER_MODEL: 'claude-sonnet-5-5',
        SEARCH_ANSWER_PROVIDER: 'anthropic',
        SEARCH_ANSWER_MODEL: 'claude-opus-5-5',
        ANTHROPIC_API_KEY: '********',
      });
      const all = screen.getByRole('radiogroup', { name: 'Provider for every job' });
      await userEvent.click(within(all).getByRole('radio', { name: 'OpenAI' }));
      await screen.findByText(/unsaved change/);
      await userEvent.click(within(all).getByRole('radio', { name: 'Anthropic' }));
      await waitFor(() => expect(screen.getByText(/unsaved change/).closest('[inert]')).not.toBeNull());
    });

    it('says the jobs are mixed and selects no provider when they differ', async () => {
      await renderApi({ ...SETTINGS, SEARCH_ANSWER_PROVIDER: 'anthropic', SEARCH_ANSWER_MODEL: 'claude-opus-5-5' });
      const all = await screen.findByRole('radiogroup', { name: /^Provider for every job, mixed/ });
      expect(within(all).getAllByRole('radio').filter((r) => r.getAttribute('aria-checked') === 'true')).toHaveLength(0);
      expect(screen.getByText('Mixed: each job is set below.')).toBeInTheDocument();
    });

    it('keeps an unset note writer where it is shown when only the answer job moves', async () => {
      const notesKeys = ['SEARCH_NOTES_PROVIDER', 'SEARCH_NOTES_MODEL'];
      await renderApi(SETTINGS, { defaultKeys: new Set(notesKeys) });
      expect(within(await openJob('Noting documents')).getByText(/Follows Writing answers/)).toBeInTheDocument();
      await userEvent.click(within(await openJob('Writing answers')).getByRole('radio', { name: 'Anthropic' }));
      await userEvent.click(await screen.findByRole('button', { name: /^save/i }));
      await waitFor(() =>
        expect(savedChanges()).toMatchObject({
          SEARCH_ANSWER_PROVIDER: 'anthropic',
          SEARCH_NOTES_PROVIDER: 'openai',
          SEARCH_NOTES_MODEL: 'gpt-6-luna',
        }),
      );
    });

    it('keeps an unset reader where it is shown when only the answer job moves', async () => {
      const readerKeys = ['SEARCH_READER_PROVIDER', 'SEARCH_READER_MODEL'];
      await renderApi(SETTINGS, { defaultKeys: new Set(readerKeys) });
      expect(within(await openJob('Reading documents')).getByText(/Follows Writing answers/)).toBeInTheDocument();
      await userEvent.click(within(await openJob('Writing answers')).getByRole('radio', { name: 'Anthropic' }));
      await userEvent.click(await screen.findByRole('button', { name: /^save/i }));
      await waitFor(() =>
        expect(savedChanges()).toMatchObject({
          SEARCH_ANSWER_PROVIDER: 'anthropic',
          SEARCH_READER_PROVIDER: 'openai',
          SEARCH_READER_MODEL: 'gpt-5.4',
        }),
      );
    });

    it('leaves a note writer saved on its own provider out of an answer-job-only save', async () => {
      await renderApi(SETTINGS);
      await userEvent.click(within(await openJob('Writing answers')).getByRole('radio', { name: 'Anthropic' }));
      await userEvent.click(await screen.findByRole('button', { name: /^save/i }));
      await waitFor(() => expect(savedChanges()).not.toHaveProperty('SEARCH_NOTES_PROVIDER'));
    });

    it('moves the note writer with the whole-screen switch and leaves no judge row on the page', async () => {
      await renderApi();
      expect(screen.queryByRole('group', { name: 'Checking documents' })).toBeNull();
      expect(screen.queryByText('Checking documents')).toBeNull();
      await userEvent.click(within(screen.getByRole('radiogroup', { name: 'Provider for every job' })).getByRole('radio', { name: 'Anthropic' }));
      await userEvent.click(await screen.findByRole('button', { name: /^save/i }));
      await waitFor(() =>
        expect(savedChanges()).toMatchObject({ SEARCH_NOTES_PROVIDER: 'anthropic', SEARCH_NOTES_MODEL: 'claude-haiku-5-5' }),
      );
      expect(savedChanges()).not.toHaveProperty('SEARCH_JUDGE_PROVIDER');
    });

    it('never offers Anthropic for the search index, and the switch leaves the index alone', async () => {
      await renderApi();
      const index = await openJob('Search index');
      const group = within(index).getByRole('radiogroup', { name: 'Search index provider' });
      expect(within(group).getAllByRole('radio').map((r) => r.textContent)).toEqual(['OpenAI', 'Ollama']);
      await userEvent.click(within(screen.getByRole('radiogroup', { name: 'Provider for every job' })).getByRole('radio', { name: 'Anthropic' }));
      expect(within(group).getByRole('radio', { name: 'OpenAI' })).toBeChecked();
    });

    it('moves the search index to Ollama with a model and width it can run, in one save the server takes', async () => {
      await renderApi();
      const index = await openJob('Search index');
      await userEvent.click(within(index).getByRole('radio', { name: 'Ollama' }));
      expect(within(index).getByRole('combobox', { name: 'Search index model' })).toHaveValue('nomic-embed-text');
      expect(within(index).getByText('768')).toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: /^save and re-index/i }));
      await waitFor(() =>
        expect(savedChanges()).toEqual({
          EMBEDDING_PROVIDER: 'ollama',
          EMBEDDING_MODEL: 'nomic-embed-text',
          EMBEDDING_DIMENSIONS: '768',
        }),
      );
    });

    it('asks for the dimensions of a search index model it does not know', async () => {
      await renderApi({ ...SETTINGS, EMBEDDING_PROVIDER: 'ollama', EMBEDDING_MODEL: 'nomic-embed-text', EMBEDDING_DIMENSIONS: 768 });
      const index = await openJob('Search index');
      await userEvent.selectOptions(within(index).getByRole('combobox', { name: 'Search index model' }), 'Other model…');
      const box = within(index).getByRole('textbox', { name: 'Search index model, model ID' });
      await userEvent.clear(box);
      await userEvent.type(box, 'mxbai-embed-large');
      expect(within(index).getByRole('spinbutton', { name: 'Search index dimensions' })).toHaveValue(768);
    });

    it('names the provider now chosen in the save bar, not the one whose key was just replaced', async () => {
      await renderApi({ ...SETTINGS, ANTHROPIC_API_KEY: '' });
      await userEvent.click(within(screen.getByRole('radiogroup', { name: 'Provider for every job' })).getByRole('radio', { name: 'Anthropic' }));
      expect(await screen.findByText('Anthropic needs a key')).toBeInTheDocument();
      expect(screen.queryByText('OpenAI needs a key')).toBeNull();
    });

    it('lists each provider with what it is used for, and opens an unused one to add its key', async () => {
      await renderApi({ ...SETTINGS, ANTHROPIC_API_KEY: '' });
      const openai = screen.getByRole('region', { name: 'OpenAI' });
      expect(within(openai).getByText('Used for: reading scans, sorting, answers, search index')).toBeInTheDocument();
      expect(within(openai).getByRole('button', { name: 'Test OpenAI' })).toBeInTheDocument();
      const anthropic = screen.getByRole('region', { name: 'Anthropic' });
      expect(within(anthropic).getByText('Not used')).toBeInTheDocument();
      await userEvent.click(within(anthropic).getByRole('button', { name: 'Add key for Anthropic' }));
      expect(within(anthropic).getByLabelText('API key')).toHaveFocus();
      expect(within(anthropic).getByRole('button', { name: 'Test Anthropic' })).toBeInTheDocument();
    });

    it('keeps a key Connected after saving the value it was tested on', async () => {
      let saved = false;
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string, init?: RequestInit) => {
          if (url.endsWith('/api/settings/providers')) return Promise.resolve(mockResponse({ status: 200, body: CATALOGUE }));
          if (url.endsWith('/api/settings/test-connection')) {
            return Promise.resolve(mockResponse({ status: 200, body: { ok: true } }));
          }
          const side = sideResponse(url);
          if (side !== undefined) return Promise.resolve(side);
          if (init?.method === 'PUT') saved = true;
          const settings = saved ? { ...SETTINGS, ANTHROPIC_API_KEY: '********' } : SETTINGS;
          return Promise.resolve(mockResponse({ status: 200, body: toSettingsBody(settings) }));
        }),
      );
      renderScreen('/settings/ai');
      const anthropic = await screen.findByRole('region', { name: 'Anthropic' });
      await userEvent.click(within(anthropic).getByRole('button', { name: 'Add key for Anthropic' }));
      await userEvent.type(within(anthropic).getByLabelText('API key'), 'sk-ant-new');
      await userEvent.click(within(anthropic).getByRole('button', { name: 'Test Anthropic' }));
      await waitFor(() => expect(within(anthropic).getByRole('status')).toHaveTextContent('Connected'));
      await userEvent.click(screen.getByRole('button', { name: /^save/i }));
      await waitFor(() => expect(within(anthropic).getByRole('button', { name: 'Replace' })).toBeInTheDocument());
      expect(within(anthropic).getByRole('status')).toHaveTextContent('Connected');
    });

    it('says in an alert on the page that the settings saved and a changed address could not be reached, and the toast makes way', async () => {
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string, init?: RequestInit) => {
          if (url.endsWith('/api/settings/test-connection')) {
            const body = JSON.parse(String(init?.body)) as { service: string };
            return Promise.resolve(
              mockResponse({
                status: 200,
                body:
                  body.service === 'ollama'
                    ? { ok: false, document_count: 0, detail: 'Could not reach Ollama. Check the address and your network.' }
                    : { ok: true, document_count: 0, detail: 'Connected.' },
              }),
            );
          }
          const side = sideResponse(url);
          if (side !== undefined) return Promise.resolve(side);
          return Promise.resolve(mockResponse({ status: 200, body: toSettingsBody({ ...SETTINGS, CLASSIFY_PROVIDER: 'ollama' }) }));
        }),
      );
      renderScreen('/settings/ai');
      const ollama = await screen.findByRole('region', { name: 'Ollama' });
      const change = within(ollama).queryByRole('button', { name: 'Change address for Ollama' });
      if (change !== null) await userEvent.click(change);
      const address = within(ollama).getByLabelText('Address');
      await userEvent.clear(address);
      await userEvent.type(address, 'http://nowhere.lan:11434/v1/');
      await userEvent.click(screen.getByRole('button', { name: /^save/i }));
      const alert = await screen.findByRole('alert');
      expect(alert).toHaveTextContent('Settings saved. Could not reach Ollama. Check the address and your network.');
      // A toast over the page would cover the alert's end and its Dismiss button.
      await waitFor(() => expect(screen.queryByText('Settings saved.')).toBeNull());
      expect(within(ollama).getByRole('status')).toHaveTextContent('Ollama: Could not reach Ollama');
      await userEvent.click(within(alert).getByRole('button', { name: 'Dismiss' }));
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('saves a replaced key', async () => {
      await renderApi();
      const openai = screen.getByRole('region', { name: 'OpenAI' });
      await userEvent.click(within(openai).getByRole('button', { name: 'Replace' }));
      await userEvent.type(within(openai).getByLabelText('API key'), 'sk-new');
      await userEvent.click(screen.getByRole('button', { name: /^save/i }));
      await waitFor(() => expect(savedChanges()).toEqual({ OPENAI_API_KEY: 'sk-new' }));
    });

    it('leaves no unsaved change after saving a replaced key', async () => {
      await renderApi();
      const openai = screen.getByRole('region', { name: 'OpenAI' });
      await userEvent.click(within(openai).getByRole('button', { name: 'Replace' }));
      await userEvent.type(within(openai).getByLabelText('API key'), 'sk-new');
      await userEvent.click(screen.getByRole('button', { name: /^save/i }));
      await screen.findByText('Settings saved.');
      await waitFor(() => expect(document.querySelector('[data-save-bar="shown"]')).toBeNull());
      expect(within(openai).getByRole('button', { name: 'Replace' })).toBeInTheDocument();
    });

    it('keeps a closing job editor in place until its fold has played', async () => {
      let finish = (): void => undefined;
      const animate = vi.fn(() => ({
        finished: new Promise<void>((resolve) => {
          finish = resolve;
        }),
        cancel: vi.fn(),
      }));
      Element.prototype.animate = animate as unknown as typeof Element.prototype.animate;
      Element.prototype.getAnimations = () => [];
      try {
        await renderApi();
        const row = await openJob('Reading scans');
        expect(animate).toHaveBeenCalled();
        const head = within(row).getByRole('button', { name: /^Reading scans/ });
        await userEvent.click(head);
        expect(head).toHaveAttribute('aria-expanded', 'false');
        const editor = row.querySelector('#job-ocr-editor');
        expect(editor).not.toBeNull();
        expect(editor?.closest('[inert]')).not.toBeNull();
        await act(async () => finish());
        await waitFor(() => expect(row.querySelector('#job-ocr-editor')).toBeNull());
      } finally {
        delete (Element.prototype as { animate?: unknown }).animate;
        delete (Element.prototype as { getAnimations?: unknown }).getAnimations;
      }
    });

    it('reopening a job while it folds grows it from where it stands to its full height', async () => {
      // A folding editor stands 100px tall while its fold holds; unanimated it needs 300px.
      const running: { element: Element; frames: Keyframe[]; options: KeyframeAnimationOptions; cancel: () => void; live: boolean }[] = [];
      Element.prototype.animate = function (this: Element, frames: Keyframe[], options: KeyframeAnimationOptions) {
        const animation = {
          element: this,
          frames,
          options,
          live: true,
          cancel: () => {
            animation.live = false;
          },
          finished: new Promise<void>(() => undefined),
        };
        running.push(animation);
        return animation;
      } as unknown as typeof Element.prototype.animate;
      Element.prototype.getAnimations = function (this: Element) {
        return running.filter((a) => a.element === this && a.live);
      } as unknown as typeof Element.prototype.getAnimations;
      const height = vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
        return running.some((a) => a.element === this && a.live && a.options.fill === 'forwards') ? 100 : 300;
      });
      try {
        await renderApi();
        const row = await openJob('Reading scans');
        const head = within(row).getByRole('button', { name: /^Reading scans/ });
        await userEvent.click(head);
        await userEvent.click(head);
        const grow = running.at(-1);
        expect(grow?.frames.map((frame) => frame['height'])).toEqual(['100px', '300px']);
        expect(running.filter((a) => a.options.fill === 'forwards').every((a) => !a.live)).toBe(true);
      } finally {
        height.mockRestore();
        delete (Element.prototype as { animate?: unknown }).animate;
        delete (Element.prototype as { getAnimations?: unknown }).getAnimations;
      }
    });

    it('opens the job named in the address and brings it into view', async () => {
      const scroll = vi.fn();
      Element.prototype.scrollIntoView = scroll;
      await renderApi(SETTINGS, {}, '/settings/ai#job-answer');
      expect(screen.getByRole('button', { name: /^Writing answers/ })).toHaveAttribute('aria-expanded', 'true');
      await waitFor(() => expect(scroll).toHaveBeenCalled());
      delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    });
  });

  it('renders each of the 80 keys on exactly one page, and every AI choice on the AI page alone', async () => {
    mockFetchSequence([{ status: 200, body: toSettingsBody(SETTINGS) }]);
    const router = renderScreen('/settings');
    await screen.findByRole('heading', { level: 1, name: 'Overview' });
    const homes = new Map<string, string[]>();
    for (const page of SETTINGS_PAGES) {
      await act(() => router.navigate(page.path));
      await screen.findByRole('heading', { level: 1, name: page.title });
      const shown = Array.from(document.querySelectorAll('[data-keys]')).flatMap((el) =>
        (el.getAttribute('data-keys') ?? '').split(' '),
      );
      expect(new Set(shown).size).toBe(shown.length);
      expect([...shown].sort()).toEqual([...pageKeys(page)].sort());
      for (const key of shown) homes.set(key, [...(homes.get(key) ?? []), page.id]);
    }
    expect(homes.size).toBe(80);
    for (const [key, pages] of homes) {
      expect(pages, key).toHaveLength(1);
      if (/^(OCR|CLASSIFY|SEARCH_[A-Z]+|EMBEDDING)_(PROVIDER|MODELS?|REASONING_EFFORT)$/.test(key)) expect(pages).toEqual(['ai']);
    }
  });

  describe('the address for links', () => {
    it('shows empty with words, not an address, as its placeholder when not set, and saves nothing for it', async () => {
      const body = toSettingsBody(SETTINGS, {
        defaultKeys: new Set(['PAPERLESS_PUBLIC_URL']),
        defaultValues: { PAPERLESS_PUBLIC_URL: 'http://paperless:8000' },
      });
      mockFetchSequence([{ status: 200, body }]);
      renderScreen('/settings/paperless');
      const field = await screen.findByRole('textbox', { name: 'Address for links' });
      expect(field).toHaveValue('');
      expect(field).toHaveAttribute('placeholder', 'Same as the Paperless address');
      expect(screen.queryByText('Default', { selector: 'span' })).toBeNull();
      await userEvent.click(screen.getByRole('switch', { name: 'Allow unencrypted connections' }));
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
      renderScreen('/settings/ai');
      const card = await screen.findByRole('region', { name: 'OpenAI' });
      const key = within(card).getByLabelText('API key');
      expect(key).toHaveValue('');
      expect(key).toHaveAttribute('placeholder', 'Not set');
      expect(within(card).queryByRole('button', { name: 'Replace' })).toBeNull();
      expect(within(card).getByRole('status')).toHaveTextContent('No API key yet');
    });

    it('stops a save while jobs still run on that provider, and Fix leads to the key from any page', async () => {
      mockFetchSequence([{ status: 200, body: withClearedOpenAiKey() }]);
      const router = renderScreen('/settings/search');
      await screen.findByRole('spinbutton', { name: 'Documents per answer' });
      await userEvent.click(screen.getByRole('button', { name: 'Increase Documents per answer' }));
      expect(screen.queryByRole('button', { name: /^save/i })).toBeNull();
      expect(screen.getByText('OpenAI needs a key')).toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: 'Add key' }));
      expect(router.state.location.pathname).toBe('/settings/ai');
      const card = await screen.findByRole('region', { name: 'OpenAI' });
      await waitFor(() => expect(within(card).getByLabelText('API key')).toHaveFocus());
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      await userEvent.type(within(card).getByLabelText('API key'), 'sk-sample');
      // The edit made before is still there beside the key.
      expect(screen.getByText(/2 unsaved changes/)).toBeInTheDocument();
    });

    it('leads to the key on the AI page itself when only the search index needs it', async () => {
      const body = withClearedOpenAiKey();
      body.settings = body.settings.map((item) =>
        item.key.endsWith('_PROVIDER') && item.key !== 'EMBEDDING_PROVIDER' ? { ...item, value: 'anthropic' } : item,
      );
      body.settings.push({ ...body.settings[0]!, key: 'ANTHROPIC_API_KEY', value: '********', is_secret: true });
      mockFetchSequence([{ status: 200, body }]);
      const router = renderScreen('/settings/ai');
      const openai = await screen.findByRole('region', { name: 'OpenAI' });
      expect(within(openai).getByText('Used for: search index')).toBeInTheDocument();
      await userEvent.click(screen.getByRole('switch', { name: 'Cheaper, slower processing' }));
      (document.activeElement as HTMLElement | null)?.blur();
      await userEvent.click(screen.getByRole('button', { name: 'Add key' }));
      await waitFor(() => expect(within(openai).getByLabelText('API key')).toHaveFocus());
      expect(router.state.location.pathname).toBe('/settings/ai');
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
    await screen.findByRole('group', { name: 'Status' });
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
    await screen.findByRole('group', { name: 'Status' });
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
