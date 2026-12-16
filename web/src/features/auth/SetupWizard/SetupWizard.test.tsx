import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { queryKeys } from '../../../api/hooks';
import { ADMIN, FRESH_SETTINGS, bodiesOf, type Call, fakeServer, readiness, renderWizard, setting } from './testServer';
import { CATALOGUE } from '../../settings/AiPage/__fixtures__/catalogue';
import { applyGlobalProvider } from '../../settings/providerSwitch';

afterEach(() => {
  vi.unstubAllGlobals();
});

const TOKEN_OK = { 'GET /api/setup/readiness': { json: readiness(['admin', 'paperless_token']) } };

async function passToken(token = 'tok-123'): Promise<void> {
  await userEvent.type(screen.getByLabelText('Setup token'), token);
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }));
  await screen.findByRole('heading', { name: 'Create your admin account' });
}

async function fillAccount({ name = '', email = '' } = {}): Promise<void> {
  await userEvent.type(screen.getByLabelText('Username'), 'alex.morgan');
  if (name !== '') await userEvent.type(screen.getByLabelText('Your name (optional)'), name);
  if (email !== '') await userEvent.type(screen.getByLabelText('Email (optional)'), email);
  await userEvent.type(screen.getByLabelText('Password'), 'correct-horse-battery');
  await userEvent.type(screen.getByLabelText('Confirm password'), 'correct-horse-battery');
}

describe('SetupWizard: setup token', () => {
  it('asks for the token before checking anything', async () => {
    const calls = fakeServer(TOKEN_OK);
    renderWizard();
    await userEvent.click(screen.getByRole('button', { name: 'Continue' }));
    expect(screen.getByText('Enter the setup token from the server log.')).toBeInTheDocument();
    expect(calls).toHaveLength(0);
  });

  it('tells where in the server log the token is', async () => {
    fakeServer({});
    renderWizard();
    expect(await screen.findByText(/Look in the log for/)).toBeInTheDocument();
  });

  it('sends the trimmed token in the setup-token header and moves to the account', async () => {
    const calls = fakeServer(TOKEN_OK);
    renderWizard();
    await passToken('  tok-123 ');
    expect(calls[0]?.headers['X-Setup-Token']).toBe('tok-123');
    expect(screen.getByText(/Step 2 of 5/)).toBeInTheDocument();
  });

  it('says a refused token does not match and stays on the token', async () => {
    fakeServer({ 'GET /api/setup/readiness': { status: 401, json: { detail: 'Enter the setup token shown in the server log.' } } });
    renderWizard();
    await userEvent.type(screen.getByLabelText('Setup token'), 'wrong');
    await userEvent.click(screen.getByRole('button', { name: 'Continue' }));
    expect(await screen.findByText(/does not match/)).toBeInTheDocument();
    expect(screen.getByLabelText('Setup token')).toHaveFocus();
  });
});

describe('SetupWizard: admin account', () => {
  it('checks the account locally and sends nothing while it is wrong', async () => {
    const calls = fakeServer(TOKEN_OK);
    renderWizard();
    await passToken();
    await userEvent.type(screen.getByLabelText('Username'), 'ab');
    await userEvent.type(screen.getByLabelText('Password'), 'correct-horse-battery');
    await userEvent.type(screen.getByLabelText('Confirm password'), 'something-else-entirely');
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }));
    expect(screen.getByText(/between 3 and 64 characters/)).toBeInTheDocument();
    expect(screen.getByText('The passwords do not match.')).toBeInTheDocument();
    expect(screen.getByLabelText('Username')).toHaveFocus();
    expect(bodiesOf(calls, 'POST /api/setup')).toHaveLength(0);
  });

  it('leaves out an empty email and name, and sends them when given', async () => {
    const calls = fakeServer({ ...TOKEN_OK, 'POST /api/setup': { status: 201, json: { user: ADMIN } } });
    renderWizard();
    await passToken();
    await fillAccount();
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }));
    await screen.findByRole('heading', { name: 'Connect your services' });
    expect(bodiesOf(calls, 'POST /api/setup')[0]).toEqual({
      token: 'tok-123',
      username: 'alex.morgan',
      password: 'correct-horse-battery',
    });
  });

  it('sends the name and email when they are filled in', async () => {
    const calls = fakeServer({ ...TOKEN_OK, 'POST /api/setup': { status: 201, json: { user: ADMIN } } });
    renderWizard();
    await passToken();
    await fillAccount({ name: ' Alex Morgan ', email: 'alex@example.com' });
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }));
    expect(bodiesOf(calls, 'POST /api/setup')[0]).toMatchObject({ display_name: 'Alex Morgan', email: 'alex@example.com' });
  });

  it('goes back to the token when the server no longer accepts it', async () => {
    fakeServer({ ...TOKEN_OK, 'POST /api/setup': { status: 403, json: { detail: 'Invalid setup token.' } } });
    renderWizard();
    await passToken();
    await fillAccount();
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }));
    expect(await screen.findByRole('heading', { name: 'Set up Paperless AI' })).toBeInTheDocument();
    expect(screen.getByText(/does not match/)).toBeInTheDocument();
  });

  it('puts a validation message from the server on the field it names', async () => {
    fakeServer({ ...TOKEN_OK, 'POST /api/setup': { status: 422, json: { detail: 'Enter a valid email address.' } } });
    renderWizard();
    await passToken();
    await fillAccount({ email: 'alex@' });
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }));
    expect(await screen.findByText('Enter a valid email address.')).toBeInTheDocument();
    expect(screen.getByLabelText('Email (optional)')).toHaveFocus();
  });

  it('skips the steps the checklist says are done once the account exists', async () => {
    let created = false;
    fakeServer({
      'GET /api/setup/readiness': () => ({ json: created ? readiness(['index_built']) : readiness(['admin']) }),
      'POST /api/setup': () => {
        created = true;
        return { status: 201, json: { user: ADMIN } };
      },
    });
    renderWizard();
    await passToken();
    await fillAccount();
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }));
    expect(await screen.findByRole('heading', { name: 'Setup is done' })).toBeInTheDocument();
    expect(screen.getByText(/Step 5 of 5/)).toBeInTheDocument();
  });
});

describe('SetupWizard: connections', () => {
  function connectionsServer(extra: Record<string, unknown> = {}) {
    return fakeServer({
      'GET /api/setup/readiness': { json: readiness(['paperless_token', 'paperless_reachable', 'openai_key', 'pipeline_tags']) },
      'GET /api/settings': { json: { settings: FRESH_SETTINGS, reindex_triggered: false } },
      'PUT /api/settings': { json: { settings: FRESH_SETTINGS, reindex_triggered: false } },
      'GET /api/setup/pipeline-tags': { json: { tags: [] } },
      'POST /api/settings/test-connection': { json: { ok: true, document_count: 3, detail: 'Connected.' } },
      ...(extra as Record<string, { json: unknown }>),
    });
  }

  /** Paperless refuses its token; every other service answers. */
  const PAPERLESS_REFUSES = {
    'POST /api/settings/test-connection': (body: unknown) =>
      (body as { service: string }).service === 'paperless'
        ? { json: { ok: false, document_count: 0, detail: 'Paperless rejected the access token (401).' } }
        : { json: { ok: true, document_count: 0, detail: 'Connected.' } },
  };

  it('tests what was not tested on Save and continue, and stays to say why one failed', async () => {
    const calls = connectionsServer(PAPERLESS_REFUSES);
    renderWizard({ needed: false, me: ADMIN });
    await userEvent.type(await screen.findByLabelText('Access token'), 'pl-wrong');
    await userEvent.type(screen.getByLabelText('OpenAI API key'), 'sk-sample');
    await userEvent.click(screen.getByRole('button', { name: 'Save and continue' }));
    expect(await screen.findByRole('button', { name: 'Continue anyway' })).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent(/Paperless/);
    expect(screen.getByRole('heading', { name: 'Connect your services' })).toBeInTheDocument();
    expect(bodiesOf(calls, 'POST /api/settings/test-connection').map((b) => (b as { service: string }).service).sort()).toEqual([
      'openai',
      'paperless',
    ]);
    expect(bodiesOf(calls, 'PUT /api/settings')).toHaveLength(0);
  });

  it('offers Back to the account step, which an account already made moves past', async () => {
    connectionsServer();
    renderWizard({ needed: false, me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: 'Back' }));
    expect(await screen.findByRole('heading', { name: 'Create your admin account' })).toBeInTheDocument();
  });

  it('goes on when asked, and the last step lists the failed connection as still to do', async () => {
    const calls = connectionsServer({ ...PAPERLESS_REFUSES, 'GET /api/setup/readiness': { json: readiness([]) } });
    renderWizard({ needed: false, me: ADMIN });
    // Everything reads as set, so the wizard opens on its last step; go back to the connections.
    await userEvent.click(await screen.findByRole('button', { name: 'Back' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Back' }));
    await userEvent.type(await screen.findByLabelText('Access token'), 'pl-wrong');
    await userEvent.type(screen.getByLabelText('OpenAI API key'), 'sk-sample');
    await userEvent.click(screen.getByRole('button', { name: 'Save and continue' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Continue anyway' }));
    expect(bodiesOf(calls, 'PUT /api/settings')).toHaveLength(1);
    await userEvent.click(await screen.findByRole('button', { name: 'Skip for now' }));

    expect(await screen.findByRole('heading', { level: 1 })).not.toHaveTextContent(/ready|done/i);
    const todo = await screen.findByRole('list', { name: 'Still to do' });
    expect(within(todo).getByText(/Paperless did not connect/)).toBeInTheDocument();
    const done = screen.getByRole('list', { name: 'Done' });
    expect(within(done).queryByText('paperless_token message')).not.toBeInTheDocument();
    expect(within(done).queryByText('paperless_reachable message')).not.toBeInTheDocument();
    expect(within(done).getByText('admin message')).toBeInTheDocument();
  });

  it('reports a passed Paperless test with its document count', async () => {
    const calls = connectionsServer({
      'POST /api/settings/test-connection': { json: { ok: true, document_count: 1204, detail: 'Connected to Paperless successfully.' } },
    });
    renderWizard({ needed: false, me: ADMIN });
    await screen.findByRole('heading', { name: 'Connect your services' });
    await userEvent.type(await screen.findByLabelText('Access token'), 'pl-token');
    await userEvent.click(screen.getByRole('button', { name: 'Test Paperless' }));
    expect(await screen.findByText('Connected · 1,204 documents')).toBeInTheDocument();
    expect(bodiesOf(calls, 'POST /api/settings/test-connection')[0]).toMatchObject({
      service: 'paperless',
      paperless_url: 'http://paperless:8000',
      paperless_token: 'pl-token',
    });
  });

  it('shows the reason a test failed', async () => {
    connectionsServer({
      'POST /api/settings/test-connection': { json: { ok: false, document_count: 0, detail: 'Paperless rejected the access token (401). Check the token.' } },
    });
    renderWizard({ needed: false, me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: 'Test Paperless' }));
    expect(await screen.findByText(/rejected the access token/)).toBeInTheDocument();
  });

  it('asks for the secrets that are not set yet before saving', async () => {
    const calls = connectionsServer();
    renderWizard({ needed: false, me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: 'Save and continue' }));
    expect(screen.getByText('Enter a Paperless access token.')).toBeInTheDocument();
    expect(screen.getByText('Enter your OpenAI API key.')).toBeInTheDocument();
    expect(bodiesOf(calls, 'PUT /api/settings')).toHaveLength(0);
  });

  it('waits for the list of models before saving a changed provider, so every job moves with it', async () => {
    let asked = 0;
    const calls = connectionsServer({
      'GET /api/settings/providers': () => (++asked === 1 ? { status: 503, json: { detail: 'Busy' } } : { json: CATALOGUE }),
    });
    renderWizard({ needed: false, me: ADMIN });
    await userEvent.type(await screen.findByLabelText('Access token'), 'pl-token');
    await userEvent.click(screen.getByRole('radio', { name: 'Anthropic' }));
    await userEvent.type(screen.getByLabelText('Anthropic API key'), 'sk-ant-sample');
    await userEvent.type(screen.getByLabelText('OpenAI API key, for the search index'), 'sk-sample');
    await userEvent.click(screen.getByRole('button', { name: 'Save and continue' }));
    expect(await screen.findByRole('heading', { name: 'Choose your tags' })).toBeInTheDocument();
    expect(bodiesOf(calls, 'PUT /api/settings')[0]).toEqual({
      changes: {
        PAPERLESS_TOKEN: 'pl-token',
        ANTHROPIC_API_KEY: 'sk-ant-sample',
        OPENAI_API_KEY: 'sk-sample',
        ...applyGlobalProvider({}, 'anthropic', CATALOGUE),
      },
    });
  });

  it('saves nothing and says why when a changed provider cannot load its models', async () => {
    const calls = connectionsServer();
    renderWizard({ needed: false, me: ADMIN });
    await userEvent.type(await screen.findByLabelText('Access token'), 'pl-token');
    await userEvent.click(screen.getByRole('radio', { name: 'Anthropic' }));
    await userEvent.type(screen.getByLabelText('Anthropic API key'), 'sk-ant-sample');
    await userEvent.type(screen.getByLabelText('OpenAI API key, for the search index'), 'sk-sample');
    await userEvent.click(screen.getByRole('button', { name: 'Save and continue' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/models/);
    expect(screen.getByRole('heading', { name: 'Connect your services' })).toBeInTheDocument();
    expect(bodiesOf(calls, 'PUT /api/settings')).toHaveLength(0);
  });

  it('leaves every job as it is when the provider is not changed', async () => {
    // A mixed setup: reading scans on Anthropic, the rest on OpenAI.
    const saved = [
      ...FRESH_SETTINGS.map((item) =>
        item.key === 'PAPERLESS_TOKEN' || item.key === 'OPENAI_API_KEY' ? { ...item, value: '********' } : item,
      ),
      setting('OCR_PROVIDER', 'anthropic'),
      setting('OCR_MODELS', 'claude-sonnet-5-5'),
      setting('CLASSIFY_MODELS', 'gpt-5.4-mini'),
    ];
    const calls = connectionsServer({
      'GET /api/settings': { json: { settings: saved, reindex_triggered: false } },
      'GET /api/settings/providers': { json: CATALOGUE },
    });
    renderWizard({ needed: false, me: ADMIN });
    await userEvent.clear(await screen.findByLabelText('Address'));
    await userEvent.type(screen.getByLabelText('Address'), 'http://paperless.lan:8000');
    await userEvent.click(screen.getByRole('button', { name: 'Save and continue' }));
    expect(await screen.findByRole('heading', { name: 'Choose your tags' })).toBeInTheDocument();
    expect(bodiesOf(calls, 'PUT /api/settings')).toEqual([{ changes: { PAPERLESS_URL: 'http://paperless.lan:8000' } }]);
  });

  it('asks about http:// in the Paperless card, under its address, and points Ollama to it', async () => {
    connectionsServer({ 'GET /api/settings/providers': { json: CATALOGUE } });
    renderWizard({ needed: false, me: ADMIN });
    const paperless = within(await screen.findByRole('region', { name: 'Paperless' }));
    const allow = paperless.getByRole('checkbox', { name: /Allow http:\/\/ addresses/ });
    const follows = (a: Element, b: Element): boolean => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
    expect(follows(paperless.getByLabelText('Address'), allow)).toBe(true);
    expect(follows(allow, paperless.getByLabelText('Access token'))).toBe(true);

    await userEvent.click(screen.getByRole('radio', { name: 'Ollama' }));
    expect(screen.getByLabelText('Ollama address')).toHaveAccessibleDescription(/Allow http:\/\/ addresses/);
  });

  it('shows the provider every job already runs on', async () => {
    const saved = [
      ...FRESH_SETTINGS,
      ...['OCR_PROVIDER', 'CLASSIFY_PROVIDER', 'SEARCH_PLANNER_PROVIDER', 'SEARCH_JUDGE_PROVIDER', 'SEARCH_ANSWER_PROVIDER'].map((key) =>
        setting(key, 'anthropic'),
      ),
    ];
    connectionsServer({ 'GET /api/settings': { json: { settings: saved, reindex_triggered: false } } });
    renderWizard({ needed: false, me: ADMIN });
    expect(await screen.findByRole('radio', { name: 'Anthropic' })).toHaveAttribute('aria-checked', 'true');
  });

  it('puts every job on the chosen provider, as the AI settings switch does', async () => {
    const calls = connectionsServer({ 'GET /api/settings/providers': { json: CATALOGUE } });
    renderWizard({ needed: false, me: ADMIN });
    await userEvent.type(await screen.findByLabelText('Access token'), 'pl-token');
    await userEvent.click(screen.getByRole('radio', { name: 'Anthropic' }));
    await userEvent.type(screen.getByLabelText('Anthropic API key'), 'sk-ant-sample');
    await userEvent.type(screen.getByLabelText('OpenAI API key, for the search index'), 'sk-sample');
    await userEvent.click(screen.getByRole('button', { name: 'Save and continue' }));
    expect(await screen.findByRole('heading', { name: 'Choose your tags' })).toBeInTheDocument();
    expect(bodiesOf(calls, 'PUT /api/settings')[0]).toEqual({
      changes: {
        PAPERLESS_TOKEN: 'pl-token',
        LLM_PROVIDER: 'anthropic',
        ANTHROPIC_API_KEY: 'sk-ant-sample',
        OPENAI_API_KEY: 'sk-sample',
        ...applyGlobalProvider({}, 'anthropic', CATALOGUE),
      },
    });
    expect(bodiesOf(calls, 'PUT /api/settings')[0]).toMatchObject({
      changes: { OCR_PROVIDER: 'anthropic', SEARCH_ANSWER_MODEL: 'claude-opus-5-5', SEARCH_JUDGE_PROVIDER: 'anthropic' },
    });
  });

  it('keeps a saved secret when its field is left empty', async () => {
    const saved = FRESH_SETTINGS.map((item) =>
      item.key === 'PAPERLESS_TOKEN' || item.key === 'OPENAI_API_KEY' ? { ...item, value: '********' } : item,
    );
    const calls = connectionsServer({ 'GET /api/settings': { json: { settings: saved, reindex_triggered: false } } });
    renderWizard({ needed: false, me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: 'Save and continue' }));
    expect(await screen.findByRole('heading', { name: 'Choose your tags' })).toBeInTheDocument();
    expect(bodiesOf(calls, 'PUT /api/settings')).toHaveLength(0);
  });

  it('shows why the server refused the settings', async () => {
    connectionsServer({ 'PUT /api/settings': { status: 400, json: { detail: 'PAPERLESS_URL must use https://.' } } });
    renderWizard({ needed: false, me: ADMIN });
    await userEvent.type(await screen.findByLabelText('Access token'), 'pl-token');
    await userEvent.type(screen.getByLabelText('OpenAI API key'), 'sk-sample');
    await userEvent.click(screen.getByRole('button', { name: 'Save and continue' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('PAPERLESS_URL must use https://.');
    expect(screen.getByRole('heading', { name: 'Connect your services' })).toBeInTheDocument();
  });
});

describe('SetupWizard: tags', () => {
  function tagsServer(tags: unknown[], extra: Record<string, unknown> = {}) {
    let nextId = 900;
    return fakeServer({
      'GET /api/setup/readiness': { json: readiness(['pipeline_tags', 'index_built']) },
      'GET /api/setup/pipeline-tags': { json: { tags } },
      'POST /api/setup/tags': (body) => ({ json: { id: nextId++, name: (body as { name: string }).name, created: true } }),
      'PUT /api/settings': { json: { settings: [], reindex_triggered: false } },
      ...(extra as Record<string, { json: unknown }>),
    });
  }

  const MISSING = [
    { setting: 'PRE_TAG_ID', tag_id: 443, exists: false, name: null },
    { setting: 'POST_TAG_ID', tag_id: 444, exists: true, name: 'Processed' },
    { setting: 'ERROR_TAG_ID', tag_id: 552, exists: false, name: null },
  ];

  it('resumes a signed-in admin at the first open step without the setup token', async () => {
    const calls = tagsServer(MISSING);
    renderWizard({ needed: false, me: ADMIN });
    expect(await screen.findByRole('heading', { name: 'Choose your tags' })).toBeInTheDocument();
    expect(calls[0]?.headers['X-Setup-Token']).toBeUndefined();
  });

  it('looks up or creates only the tags that changed, then saves their ids', async () => {
    const calls = tagsServer(MISSING);
    renderWizard({ needed: false, me: ADMIN });
    const toRead = await screen.findByLabelText('To read');
    expect(screen.getByLabelText('Read')).toHaveValue('Processed');
    await userEvent.clear(toRead);
    await userEvent.type(toRead, 'Inbox AI');
    await userEvent.click(screen.getByRole('button', { name: 'Use these tags' }));
    expect(await screen.findByRole('heading', { name: 'A few things are left' })).toBeInTheDocument();
    expect(bodiesOf(calls, 'POST /api/setup/tags')).toEqual([{ name: 'Inbox AI' }, { name: 'ai-failed' }]);
    expect(bodiesOf(calls, 'PUT /api/settings')[0]).toEqual({ changes: { PRE_TAG_ID: '900', ERROR_TAG_ID: '901' } });
  });

  it('refuses the same tag for reading and read', async () => {
    const calls = tagsServer(MISSING);
    renderWizard({ needed: false, me: ADMIN });
    const toRead = await screen.findByLabelText('To read');
    await userEvent.clear(toRead);
    await userEvent.type(toRead, 'processed ');
    await userEvent.click(screen.getByRole('button', { name: 'Use these tags' }));
    expect(screen.getByText(/Use a different tag/)).toBeInTheDocument();
    expect(bodiesOf(calls, 'POST /api/setup/tags')).toHaveLength(0);
  });

  it('can be skipped without changing anything', async () => {
    const calls = tagsServer(MISSING);
    renderWizard({ needed: false, me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: 'Skip for now' }));
    expect(await screen.findByRole('heading', { name: 'A few things are left' })).toBeInTheDocument();
    expect(bodiesOf(calls, 'POST /api/setup/tags')).toHaveLength(0);
    expect(bodiesOf(calls, 'PUT /api/settings')).toHaveLength(0);
    expect(within(screen.getByRole('list', { name: 'Setup steps' })).getByText('Tags, skipped')).toBeInTheDocument();
  });

  it('claims nothing about what is left while the checklist is still loading', async () => {
    const calls = tagsServer(MISSING);
    const answer = globalThis.fetch;
    let release: () => void = () => undefined;
    let first = true;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) =>
      String(input) === '/api/setup/readiness' && !first ? gate.then(() => answer(input, init)) : answer(input, init),
    );
    renderWizard({ needed: false, me: ADMIN });
    const skip = await screen.findByRole('button', { name: 'Skip for now' });
    first = false;
    await userEvent.click(skip);
    expect(await screen.findByRole('heading', { name: 'Checking your setup' })).toBeInTheDocument();
    expect(screen.getAllByText('Checking your setup')).toHaveLength(1);
    expect(screen.queryByText('A few things are left')).not.toBeInTheDocument();
    expect(screen.queryByText(/You can start now/)).not.toBeInTheDocument();
    release();
    expect(await screen.findByRole('heading', { name: 'A few things are left' })).toBeInTheDocument();
    expect(calls.length).toBeGreaterThan(0);
  });

  it('says it could not check, instead of listing nothing, and checks again on request', async () => {
    let failing = false;
    tagsServer(MISSING, {
      'GET /api/setup/readiness': () => (failing ? { status: 500, json: { detail: 'Boom' } } : { json: readiness(['pipeline_tags']) }),
    });
    renderWizard({ needed: false, me: ADMIN });
    const skip = await screen.findByRole('button', { name: 'Skip for now' });
    failing = true;
    await userEvent.click(skip);
    expect(await screen.findByRole('heading', { name: 'Couldn’t check your setup' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'A few things are left' })).not.toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent(/did not answer.*Settings page/);
    failing = false;
    // Hold the retry's answer back, to see the step while it runs.
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => (release = resolve));
    const answer = fetch;
    vi.stubGlobal('fetch', (...args: Parameters<typeof fetch>) => held.then(() => answer(...args)));
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('button', { name: 'Checking…' })).toBeDisabled();
    expect(screen.getByRole('heading', { name: 'Couldn’t check your setup' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Checking your setup' })).not.toBeInTheDocument();
    release();
    expect(await screen.findByRole('heading', { name: 'A few things are left' })).toBeInTheDocument();
  });

  it('can still be skipped when Paperless cannot be reached', async () => {
    tagsServer([], { 'GET /api/setup/pipeline-tags': { status: 502, json: { detail: 'Could not reach Paperless.' } } });
    renderWizard({ needed: false, me: ADMIN });
    expect(await screen.findByText('Could not reach Paperless.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Skip for now' }));
    expect(await screen.findByRole('heading', { name: 'A few things are left' })).toBeInTheDocument();
  });
});

describe('SetupWizard: done', () => {
  it('lists what is still open and opens the app on finish', async () => {
    fakeServer({ 'GET /api/setup/readiness': { json: readiness(['admin']) } });
    const client = renderWizard({ needed: false, me: ADMIN });
    const list = await screen.findByRole('list', { name: 'Still to do' });
    expect(within(list).getByText('admin message')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Start using Paperless AI' }));
    expect(await screen.findByText('Home')).toBeInTheDocument();
    expect(client.getQueryData(queryKeys.me())).toEqual({ user: ADMIN });
  });

  it('signs the account it created into the app on finish', async () => {
    let created = false;
    fakeServer({
      'GET /api/setup/readiness': () => ({ json: created ? readiness() : readiness(['admin']) }),
      'POST /api/setup': () => {
        created = true;
        return { status: 201, json: { user: ADMIN } };
      },
      'GET /api/auth/me': { json: { user: ADMIN } },
    });
    const client = renderWizard();
    await passToken();
    await fillAccount();
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Start using Paperless AI' }));
    expect(await screen.findByText('Home')).toBeInTheDocument();
    // The gate reads both: setup no longer needed, and this admin signed in.
    expect(client.getQueryData(queryKeys.setupStatus())).toEqual({ needed: false });
    expect(client.getQueryData(queryKeys.me())).toEqual({ user: ADMIN });
  });

  it('counts the documents read so far instead of listing the index checks, and opens the index to watch', async () => {
    fakeServer({
      'GET /api/setup/readiness': { json: readiness(['index_built', 'embeddings_ready']) },
      'GET /api/index/status': { json: { health: 'ok', daemons: [], sync_progress: { done: 120, total: 2400 } } },
    });
    const client = renderWizard({ needed: false, me: ADMIN });
    expect(await screen.findByText('120 of 2,400 documents read')).toBeInTheDocument();
    expect(screen.queryByText('index_built message')).not.toBeInTheDocument();
    expect(screen.queryByText('embeddings_ready message')).not.toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Still to do' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('link', { name: 'Watch progress' }));
    expect(await screen.findByText('Index page')).toBeInTheDocument();
    expect(client.getQueryData(queryKeys.me())).toEqual({ user: ADMIN });
  });
});

describe('SetupWizard: the first read ending on the last step', () => {

  const STATS = { chunk_count: 900, last_reconcile_at: '2026-12-16T09:00:00Z', embedding_model: 'm' };
  const IDLE = { health: 'ok', daemons: [], sync_progress: null };

  /** The server as the first read ends: the checklist says so once `read` is set. */
  function serve(documents: number, firstStatus: unknown, more: Record<string, { json: unknown }> = {}): { finish: () => void; calls: Call[] } {
    let read = false;
    const calls = fakeServer({
      'GET /api/setup/readiness': () => ({ json: read ? readiness() : readiness(['index_built', 'embeddings_ready']) }),
      // The indexer's own count of documents handled moves as it reads them.
      'GET /api/index/status': () => ({ json: read ? { ...IDLE, daemons: [{ name: 'reconcile', state: 'up', processed_count: documents }] } : firstStatus }),
      'GET /api/stats': { json: { ...STATS, document_count: documents } },
      ...more,
    });
    return { finish: () => { read = true; }, calls };
  }

  it('says every document is read when a small archive is read before any count shows', async () => {
    const server = serve(321, IDLE);
    const client = renderWizard({ needed: false, me: ADMIN });
    await screen.findByRole('heading', { name: 'Reading your documents' });
    server.finish();
    await client.refetchQueries({ queryKey: queryKeys.indexStatus() });
    expect(await screen.findByText('All 321 documents read')).toBeInTheDocument();
    expect(screen.queryByText(/Starting in a moment/)).not.toBeInTheDocument();
  });

  it('says every document is read once a counted read ends, not that it is starting', async () => {
    const server = serve(2412, { health: 'ok', daemons: [], sync_progress: { done: 340, total: 2412 } });
    const client = renderWizard({ needed: false, me: ADMIN });
    expect(await screen.findByText('340 of 2,412 documents read')).toBeInTheDocument();
    server.finish();
    await client.refetchQueries({ queryKey: queryKeys.indexStatus() });
    expect(await screen.findByText('All 2,412 documents read')).toBeInTheDocument();
    expect(screen.queryByText(/Starting in a moment/)).not.toBeInTheDocument();
  });

  it('does not ask for the checklist again on every status poll while the indexer sits idle', async () => {
    const server = serve(0, { health: 'ok', daemons: [], sync_progress: null });
    const client = renderWizard({ needed: false, me: ADMIN });
    await screen.findByRole('heading', { name: 'Reading your documents' });
    const checklistCalls = () => server.calls.filter((call) => call.route === 'GET /api/setup/readiness').length;
    await waitFor(() => expect(server.calls.filter((call) => call.route === 'GET /api/index/status').length).toBeGreaterThan(0));
    const before = checklistCalls();
    for (let poll = 0; poll < 3; poll++) await client.refetchQueries({ queryKey: queryKeys.indexStatus() });
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(checklistCalls()).toBe(before);
  });

  it('says the read is over when it ends between two status polls that never show it or count it', async () => {
    let read = false;
    const calls = fakeServer({
      'GET /api/setup/readiness': () => ({ json: read ? readiness() : readiness(['index_built', 'embeddings_ready']) }),
      'GET /api/index/status': { json: { health: 'ok', daemons: [{ name: 'reconcile', state: 'up', processed_count: 0 }], sync_progress: null } },
      'GET /api/stats': () => ({ json: { ...STATS, document_count: read ? 5 : 0, last_reconcile_at: read ? STATS.last_reconcile_at : null } }),
    });
    const client = renderWizard({ needed: false, me: ADMIN });
    // The checklist asked once on opening and once more when the indexer was first seen idle.
    await waitFor(() => expect(calls.filter((call) => call.route === 'GET /api/setup/readiness').length).toBe(2));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.getByText('Starting in a moment.')).toBeInTheDocument();
    read = true;
    await client.refetchQueries({ queryKey: queryKeys.stats() });
    await client.refetchQueries({ queryKey: queryKeys.indexStatus() });
    expect(await screen.findByText('All 5 documents read')).toBeInTheDocument();
  });

  it('counts the documents read from the stats after the read ended, not from those fetched part-way', async () => {
    let read = false;
    fakeServer({
      'GET /api/setup/readiness': () => ({ json: read ? readiness() : readiness(['index_built', 'embeddings_ready']) }),
      'GET /api/index/status': () => ({ json: read ? IDLE : { ...IDLE, sync_progress: { done: 120, total: 321 } } }),
      'GET /api/stats': () => ({ json: { ...STATS, document_count: read ? 321 : 120, last_reconcile_at: read ? STATS.last_reconcile_at : null } }),
    });
    const client = renderWizard({ needed: false, me: ADMIN });
    // As in the app, where data a minute old is not fetched again on mount.
    client.setDefaultOptions({ queries: { retry: false, staleTime: 60_000 } });
    expect(await screen.findByText('120 of 321 documents read')).toBeInTheDocument();
    await waitFor(() => expect(client.getQueryData(queryKeys.stats())).toMatchObject({ document_count: 120 }));
    read = true;
    await client.refetchQueries({ queryKey: queryKeys.indexStatus() });
    expect(await screen.findByText('All 321 documents read')).toBeInTheDocument();
  });

  it('says how many could not be read instead of that all were', async () => {
    const server = serve(9, { health: 'ok', daemons: [], sync_progress: null }, {
      'GET /api/index/failed': { json: { documents: [{ document_id: 7, title: 'Scan', failure_count: 3 }] } },
      'GET /api/index/activity': {
        json: { cycles: [{ id: 2, kind: 'sync', started_at: '2026-12-16T09:00:00Z', finished_at: '2026-12-16T09:05:00Z', ok: true, summary: { indexed: 8, skipped: 2 }, detail: '' }] },
      },
    });
    const client = renderWizard({ needed: false, me: ADMIN });
    await screen.findByRole('heading', { name: 'Reading your documents' });
    server.finish();
    await client.refetchQueries({ queryKey: queryKeys.indexStatus() });
    expect(await screen.findByText('9 documents read, 3 couldn’t be read')).toBeInTheDocument();
    expect(screen.queryByText(/^All /)).not.toBeInTheDocument();
  });
});

describe('SetupWizard: done after skipping the tags', () => {
  it('does not say the tags exist, and says they are still to choose', async () => {
    fakeServer({
      'GET /api/setup/readiness': { json: readiness(['pipeline_tags']) },
      'GET /api/setup/pipeline-tags': { json: { tags: [] } },
    });
    renderWizard({ needed: false, me: ADMIN });
    // The checklist then says the tags exist, as Paperless happens to have the default ones.
    fakeServer({ 'GET /api/setup/readiness': { json: readiness(['index_built']) } });
    await userEvent.click(await screen.findByRole('button', { name: 'Skip for now' }));
    const todo = await screen.findByRole('list', { name: 'Still to do' });
    expect(within(todo).getByText(/skipped/i)).toBeInTheDocument();
    expect(screen.queryByText('pipeline_tags message')).not.toBeInTheDocument();
  });
});
