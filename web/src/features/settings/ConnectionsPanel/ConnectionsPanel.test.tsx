import React from 'react';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ConnectionsPanel } from './ConnectionsPanel';
import type { SettingsSection } from '../fieldModel/types';
import { SETTINGS_SECTIONS } from '../fieldModel/sections';
import { ApiError } from '../../../api/client';
import type { SettingItem } from '../../../api/types';
import { CATALOGUE, SAVED_OPENAI } from '../AiProviderCard/__fixtures__/catalogue';

const BASE_SECTION = SETTINGS_SECTIONS.find((s) => s.id === 'connections')! as SettingsSection;

const CONNECTIONS_SECTION = BASE_SECTION;

// Matches SECRET_MASK in settings_routes.py.
const MASK = '********';

const DRAFT_OPENAI: Record<string, string> = {
  LLM_PROVIDER: 'openai',
  PAPERLESS_URL: 'http://paperless.lan:8000',
  PAPERLESS_PUBLIC_URL: 'http://paperless.lan:8000',
  PAPERLESS_TOKEN: MASK,
  OPENAI_API_KEY: MASK,
  OLLAMA_BASE_URL: '',
};

const DRAFT_OLLAMA: Record<string, string> = {
  ...DRAFT_OPENAI,
  LLM_PROVIDER: 'ollama',
  OLLAMA_BASE_URL: 'http://ollama.lan:11434/v1/',
};

const DRAFT_EMPTY_CREDS: Record<string, string> = {
  LLM_PROVIDER: 'openai',
  PAPERLESS_URL: '',
  PAPERLESS_PUBLIC_URL: '',
  PAPERLESS_TOKEN: '',
  OPENAI_API_KEY: '',
  OLLAMA_BASE_URL: '',
};

const mockMutateAsync = vi.fn().mockResolvedValue({ ok: true, document_count: 42, detail: 'ok' });

let savedItems: SettingItem[] | undefined;
let catalogueFailed = false;

vi.mock('../../../api/hooks/settings', () => ({
  useSettings: () => ({ data: savedItems === undefined ? undefined : { settings: savedItems } }),
  useProviderCatalogue: () =>
    catalogueFailed ? { data: undefined, isError: true } : { data: CATALOGUE, isError: false },
  useTestConnection: () => ({
    mutateAsync: mockMutateAsync,
    isPending: false,
    isError: false,
    isSuccess: false,
  }),
}));

function makeWrapper() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return function Wrapper({ children }: { children: React.ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

function settingItems(values: Record<string, string>): SettingItem[] {
  return Object.entries(values).map(([key, value]) => ({
    key,
    value,
    source: 'database',
    is_secret: key.endsWith('_KEY'),
    requires_reindex: false,
    default_value: null,
  }));
}

type View = 'main' | 'detail';

function renderPanel(draft: Record<string, string | boolean | string[]> = DRAFT_OPENAI, view: View = 'detail') {
  const onChangeMany = vi.fn();
  render(
    <ConnectionsPanel
      view={view}
      section={CONNECTIONS_SECTION}
      values={draft}
      onChange={() => undefined}
      onChangeMany={onChangeMany}
      reindexKeys={new Set()}
      defaultKeys={new Set()}
    />,
    { wrapper: makeWrapper() },
  );
  return { onChangeMany };
}

/** The panel over a draft that takes its own edits, as the settings screen does. */
function renderEditablePanel(initial: Record<string, string>) {
  function Harness() {
    const [draft, setDraft] = React.useState<Record<string, string>>(initial);
    return (
      <>
        <ConnectionsPanel
          view="detail"
          section={CONNECTIONS_SECTION}
          values={draft}
          // A null value is "not changing this key": back to what was loaded.
          onChange={(key, value) =>
            setDraft((prev) => ({ ...prev, [key]: value === null ? (initial[key] ?? '') : String(value) }))
          }
          onChangeMany={() => undefined}
          reindexKeys={new Set()}
          defaultKeys={new Set()}
        />
        <button type="button" onClick={() => setDraft(initial)}>Discard</button>
      </>
    );
  }
  render(<Harness />, { wrapper: makeWrapper() });
}

/** A connection's status, beside its Test. */
function statusOf(name: string): HTMLElement {
  return within(screen.getByRole('button', { name: `Test ${name}` }).closest('div')!).getByRole('status');
}

function probesOf(service: string): Array<Record<string, unknown>> {
  return (mockMutateAsync.mock.calls as unknown[][])
    .map((args) => args[0] as Record<string, unknown>)
    .filter((body) => body['service'] === service);
}

describe('ConnectionsPanel', () => {
  afterEach(() => {
    vi.clearAllMocks();
    savedItems = undefined;
    catalogueFailed = false;
  });

  it('shows Paperless with its address, token and Test on the Connections page', () => {
    renderPanel(DRAFT_OPENAI, 'main');
    const paperless = screen.getByRole('group', { name: 'Paperless' });
    expect(within(paperless).getByRole('textbox', { name: 'Address' })).toHaveValue('http://paperless.lan:8000');
    expect(within(paperless).getByLabelText('API token')).toBeInTheDocument();
    expect(within(paperless).getByRole('button', { name: 'Test Paperless' })).toBeInTheDocument();
    // The address for links and the plaintext switch are under Advanced.
    expect(screen.queryByRole('textbox', { name: 'Address for links' })).not.toBeInTheDocument();
  });

  it('keeps the rest of Paperless under Advanced, without what Connections shows', () => {
    renderPanel(DRAFT_OPENAI, 'detail');
    const paperless = screen.getByRole('group', { name: 'Paperless' });
    expect(within(paperless).getByRole('textbox', { name: 'Address for links' })).toBeInTheDocument();
    expect(within(paperless).queryByRole('textbox', { name: 'Address' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Test Paperless' })).not.toBeInTheDocument();
  });

  it('shows only the provider the AI runs on, with its key, answer model and status', () => {
    renderPanel({ ...SAVED_OPENAI, ...DRAFT_OPENAI }, 'main');
    const ai = screen.getByRole('group', { name: 'AI provider' });
    expect(within(ai).getByRole('combobox', { name: 'Answer model' })).toBeInTheDocument();
    expect(within(ai).getByLabelText('API key')).toBeInTheDocument();
    expect(within(ai).getByRole('button', { name: 'Test OpenAI' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Test Anthropic' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Test Ollama' })).not.toBeInTheDocument();
  });

  it('gives each provider in use its own key and status when the AI is split between them', () => {
    renderPanel({ ...SAVED_OPENAI, OCR_PROVIDER: 'anthropic', ANTHROPIC_API_KEY: MASK }, 'main');
    const ai = screen.getByRole('group', { name: 'AI provider' });
    expect(within(ai).getByLabelText('OpenAI API key')).toBeInTheDocument();
    expect(within(ai).getByLabelText('Anthropic API key')).toBeInTheDocument();
    expect(within(ai).getByRole('button', { name: 'Test OpenAI' })).toBeInTheDocument();
    expect(within(ai).getByRole('button', { name: 'Test Anthropic' })).toBeInTheDocument();
  });

  it('asks for the Ollama address, not a key, when the AI runs on Ollama', () => {
    renderPanel(DRAFT_OLLAMA, 'main');
    const ai = screen.getByRole('group', { name: 'AI provider' });
    expect(within(ai).getByRole('textbox', { name: 'Address' })).toHaveValue('http://ollama.lan:11434/v1/');
    expect(within(ai).queryByLabelText('API key')).not.toBeInTheDocument();
    expect(within(ai).getByRole('button', { name: 'Test Ollama' })).toBeInTheDocument();
  });

  it('always shows OpenAI card header', () => {
    renderPanel();
    expect(screen.getByRole('button', { name: 'Test OpenAI' })).toBeInTheDocument();
  });

  it('always shows the Ollama card, regardless of the chat provider', () => {
    // The Ollama card is shown regardless of LLM_PROVIDER.
    renderPanel(DRAFT_OPENAI);
    expect(screen.getByRole('button', { name: 'Test Ollama' })).toBeInTheDocument();
  });

  it('says what is missing for a service with an empty credential', () => {
    renderPanel(DRAFT_EMPTY_CREDS, 'main');
    expect(statusOf('Paperless')).toHaveTextContent('No address yet');
    expect(statusOf('OpenAI')).toHaveTextContent('No API key yet');
  });

  it('does NOT call mutateAsync for a service with empty required credential', async () => {
    mockMutateAsync.mockClear();

    renderPanel(DRAFT_EMPTY_CREDS, 'main');

    await waitFor(() => {
      expect(screen.getByRole('group', { name: 'Paperless' })).toBeInTheDocument();
    });

    expect(mockMutateAsync).not.toHaveBeenCalled();
  });

  it('puts each connection\'s status and Test in its own card, after what it tests', () => {
    renderPanel(DRAFT_OPENAI, 'main');
    for (const [card, field, name] of [
      ['Paperless', 'Address', 'Paperless'],
      ['AI provider', 'API key', 'OpenAI'],
    ] as const) {
      const group = screen.getByRole('group', { name: card });
      const test = within(group).getByRole('button', { name: `Test ${name}` });
      expect(within(group).getByLabelText(field).compareDocumentPosition(test) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    expect(screen.queryByRole('group', { name: 'Status' })).not.toBeInTheDocument();
  });

  it('holds one provider switch, the AI provider card, and no LLM_PROVIDER selector', () => {
    renderPanel(DRAFT_OPENAI, 'main');
    // The LLM_PROVIDER selector lives in the 'providers' section, not here.
    expect(screen.getAllByRole('radiogroup')).toHaveLength(1);
    expect(screen.getByRole('radiogroup', { name: /^AI provider/ })).toBeInTheDocument();
  });

  it('shows err tone + detail label when probe resolves ok:false', async () => {
    mockMutateAsync.mockResolvedValue({ ok: false, document_count: 0, detail: 'bad key' });
    renderPanel(DRAFT_OPENAI);
    await waitFor(() => {
      expect(screen.getByText('bad key')).toBeInTheDocument();
    });
  });

  it('shows err/"Error" state when probe throws', async () => {
    mockMutateAsync.mockRejectedValue(new Error('network failure'));
    renderPanel(DRAFT_OPENAI);
    await waitFor(() => {
      const errorLabels = screen.getAllByText('Error');
      expect(errorLabels.length).toBeGreaterThan(0);
    });
  });

  it('shows the server detail when the probe request is rejected', async () => {
    mockMutateAsync.mockRejectedValue(new ApiError(403, undefined, 'Admin only'));
    renderPanel(DRAFT_OPENAI);
    await waitFor(() => {
      expect(screen.getAllByText('Admin only').length).toBeGreaterThan(0);
    });
  });

  it('shows "Connected" (not a document count) when OpenAI probe resolves ok:true', async () => {
    // Use a draft with no Paperless URL so only the OpenAI probe fires.
    const onlyOpenAI = {
      ...DRAFT_OPENAI,
      PAPERLESS_URL: '',
      PAPERLESS_PUBLIC_URL: '',
      PAPERLESS_TOKEN: '',
    };
    mockMutateAsync.mockResolvedValue({ ok: true, document_count: 99, detail: 'ok' });
    renderPanel(onlyOpenAI);
    await waitFor(() => {
      expect(screen.getByText('Connected')).toBeInTheDocument();
    });
    // OpenAI must never show a doc-count string — only Paperless shows that.
    expect(screen.queryByText('99 docs')).not.toBeInTheDocument();
  });

  it('paperless probe sends paperless_token:"" when draft token is the server mask', async () => {
    mockMutateAsync.mockClear();
    mockMutateAsync.mockResolvedValue({ ok: true, document_count: 5, detail: 'ok' });

    const draft = { ...DRAFT_OPENAI, PAPERLESS_TOKEN: MASK };
    renderPanel(draft, 'main');

    await waitFor(() => expect(mockMutateAsync).toHaveBeenCalled());

    const paperlessCall = (mockMutateAsync.mock.calls as unknown[][]).find(
      (args) => (args[0] as { service: string }).service === 'paperless',
    );
    expect(paperlessCall).toBeDefined();
    expect((paperlessCall![0] as { paperless_token: string }).paperless_token).toBe('');
  });

  it('openai probe omits openai_api_key when draft key is the server mask', async () => {
    mockMutateAsync.mockClear();
    mockMutateAsync.mockResolvedValue({ ok: true, document_count: 0, detail: 'ok' });

    // Only OpenAI is configured, so only one probe fires.
    const draft = {
      LLM_PROVIDER: 'openai',
      PAPERLESS_URL: '',
      PAPERLESS_PUBLIC_URL: '',
      PAPERLESS_TOKEN: '',
      OPENAI_API_KEY: MASK,
      OLLAMA_BASE_URL: '',
    };
    renderPanel(draft);

    // Paperless is skipped, so the OpenAI probe is first in the stagger and fires at once.
    await waitFor(
      () => {
        const openaiCall = (mockMutateAsync.mock.calls as unknown[][]).find(
          (args) => (args[0] as { service: string }).service === 'openai',
        );
        expect(openaiCall).toBeDefined();
        // Absent key: the backend uses its stored value.
        expect(openaiCall![0]).not.toHaveProperty('openai_api_key');
      },
      { timeout: 1000 },
    );
  });

  it('paperless and ollama probes send the unsaved ALLOW_INSECURE_HTTP toggle', async () => {
    mockMutateAsync.mockClear();
    mockMutateAsync.mockResolvedValue({ ok: true, document_count: 0, detail: 'ok' });

    renderPanel({ ...DRAFT_OLLAMA, ALLOW_INSECURE_HTTP: true }, 'main');

    await waitFor(() => {
      const calls = (mockMutateAsync.mock.calls as unknown[][]).map(
        (args) => args[0] as { service: string; allow_insecure_http?: boolean },
      );
      const paperless = calls.find((c) => c.service === 'paperless');
      const ollama = calls.find((c) => c.service === 'ollama');
      expect(paperless?.allow_insecure_http).toBe(true);
      expect(ollama?.allow_insecure_http).toBe(true);
    });
  });

  it('omits allow_insecure_http when the toggle is not in the draft', async () => {
    mockMutateAsync.mockClear();
    mockMutateAsync.mockResolvedValue({ ok: true, document_count: 0, detail: 'ok' });

    renderPanel(DRAFT_OPENAI, 'main');

    await waitFor(() => expect(mockMutateAsync).toHaveBeenCalled());
    const paperlessCall = (mockMutateAsync.mock.calls as unknown[][]).find(
      (args) => (args[0] as { service: string }).service === 'paperless',
    );
    expect(paperlessCall![0]).not.toHaveProperty('allow_insecure_http');
  });

  it('auto-probes a configured Ollama on mount (no provider gating)', async () => {
    mockMutateAsync.mockClear();
    mockMutateAsync.mockResolvedValue({ ok: true, document_count: 0, detail: 'ok' });

    // DRAFT_OLLAMA configures the Ollama base URL; the card is always shown, so
    // the mount stagger-probe fires for it without any provider switch.
    renderPanel(DRAFT_OLLAMA);

    await waitFor(() => {
      const ollamaCalls = (mockMutateAsync.mock.calls as unknown[][]).filter(
        (args) => (args[0] as { service: string }).service === 'ollama',
      );
      expect(ollamaCalls).toHaveLength(1);
    });
  });

  it('shows Ollama as not used, and never probes it, when no step uses it', async () => {
    const withDefaultAddress = { ...DRAFT_OPENAI, OLLAMA_BASE_URL: 'http://localhost:11434/v1/' };
    renderPanel(withDefaultAddress);

    await waitFor(() => expect(probesOf('openai')).toHaveLength(1));
    expect(probesOf('ollama')).toHaveLength(0);
    expect(statusOf('Ollama')).toHaveTextContent('Not used');
  });

  it('probes Ollama when only embeddings use it', async () => {
    renderPanel({ ...DRAFT_OPENAI, OLLAMA_BASE_URL: 'http://ollama.lan:11434/v1/', EMBEDDING_PROVIDER: 'ollama' });
    await waitFor(() => expect(probesOf('ollama')).toHaveLength(1));
  });

  it('turns Ollama live as soon as a step is switched to it in the form', () => {
    const base = { ...DRAFT_OPENAI, OLLAMA_BASE_URL: 'http://ollama.lan:11434/v1/' };
    const props = {
      view: 'detail' as const,
      section: CONNECTIONS_SECTION,
      onChange: () => undefined,
      onChangeMany: () => undefined,
      reindexKeys: new Set<string>(),
      defaultKeys: new Set<string>(),
    };
    const { rerender } = render(<ConnectionsPanel {...props} values={base} />, { wrapper: makeWrapper() });
    const status = () =>
      within(screen.getByRole('button', { name: 'Test Ollama' }).closest('div')!).getByRole('status');
    expect(status()).toHaveTextContent('Not used');
    rerender(<ConnectionsPanel {...props} values={{ ...base, OCR_PROVIDER: 'ollama' }} />);
    expect(status()).toHaveTextContent('Not tested yet');
  });

  it('does NOT probe Ollama when its base URL is empty, even though the card is shown', async () => {
    mockMutateAsync.mockClear();
    mockMutateAsync.mockResolvedValue({ ok: true, document_count: 0, detail: 'ok' });

    // DRAFT_OPENAI leaves OLLAMA_BASE_URL empty — the always-shown Ollama card
    // reads "Not configured" and is never probed. Use fake timers so the stagger
    // window (200ms × 3 services = 600ms) is advanced deterministically.
    vi.useFakeTimers();
    try {
      renderPanel(DRAFT_OPENAI);
      // Advance past the full stagger window — paper@0ms, openai@200ms,
      // ollama@400ms. Nothing was scheduled for Ollama (empty URL), so
      // advancing to 700ms simply lets any real scheduled timers fire.
      await act(async () => {
        vi.advanceTimersByTime(700);
      });
      const ollamaCalls = (mockMutateAsync.mock.calls as unknown[][]).filter(
        (args) => (args[0] as { service: string }).service === 'ollama',
      );
      expect(ollamaCalls).toHaveLength(0);
    } finally {
      vi.useRealTimers();
    }
  });
  describe('the Anthropic card', () => {
    const ONLY_ANTHROPIC = { ...DRAFT_EMPTY_CREDS, ANTHROPIC_API_KEY: MASK };

    it('says it has no key and is never probed without one', async () => {
      mockMutateAsync.mockResolvedValue({ ok: true, document_count: 0, detail: 'ok' });
      renderPanel({ ...DRAFT_EMPTY_CREDS, ANTHROPIC_API_KEY: '' });
      await userEvent.click(screen.getByRole('button', { name: 'Test Anthropic' }));
      expect(statusOf('Anthropic')).toHaveTextContent('No API key yet');
      expect(probesOf('anthropic')).toHaveLength(0);
    });

    it('tests a saved key without sending it, and shows Connected', async () => {
      mockMutateAsync.mockResolvedValue({ ok: true, document_count: 0, detail: 'ok' });
      renderPanel(ONLY_ANTHROPIC);
      await waitFor(() => expect(screen.getByText('Connected')).toBeInTheDocument());
      expect(probesOf('anthropic')[0]).not.toHaveProperty('anthropic_api_key');
    });

    it('tests a newly typed key by sending it', async () => {
      mockMutateAsync.mockResolvedValue({ ok: true, document_count: 0, detail: 'ok' });
      renderPanel({ ...ONLY_ANTHROPIC, ANTHROPIC_API_KEY: 'sk-ant-new' });
      await waitFor(() => expect(probesOf('anthropic')).toHaveLength(1));
      expect(probesOf('anthropic')[0]).toMatchObject({ anthropic_api_key: 'sk-ant-new' });
    });

    it('shows "Testing…" while a test runs, then the rejection in words', async () => {
      let settle: (value: unknown) => void = () => undefined;
      mockMutateAsync.mockImplementation(
        () => new Promise((resolve) => {
          settle = resolve;
        }),
      );
      renderPanel(ONLY_ANTHROPIC);
      await waitFor(() => expect(screen.getByText('Testing…')).toBeInTheDocument());
      await act(async () => {
        settle({ ok: false, document_count: 0, detail: 'Anthropic rejected the API key.' });
      });
      expect(screen.getByText('Anthropic rejected the API key.')).toBeInTheDocument();
    });

    it('"Add Anthropic key" moves focus to the key field', async () => {
      mockMutateAsync.mockResolvedValue({ ok: true, document_count: 0, detail: 'ok' });
      renderPanel({ ...SAVED_OPENAI, OCR_PROVIDER: 'anthropic', ANTHROPIC_API_KEY: '' }, 'main');
      await userEvent.click(screen.getByRole('button', { name: 'Add Anthropic key' }));
      expect(screen.getByLabelText('Anthropic API key')).toHaveFocus();
    });
  });

  describe('after a key is edited', () => {
    it.each([
      ['OpenAI', { ...DRAFT_EMPTY_CREDS, OPENAI_API_KEY: 'sk-old' }],
      ['Anthropic', { ...DRAFT_EMPTY_CREDS, ANTHROPIC_API_KEY: 'sk-ant-old' }],
    ])('the %s card drops the old verdict and reads Not tested yet', async (service, draft) => {
      mockMutateAsync.mockResolvedValue({ ok: false, document_count: 0, detail: 'The key was rejected.' });
      renderEditablePanel(draft);
      await waitFor(() => expect(screen.getByText('The key was rejected.')).toBeInTheDocument());
      await userEvent.click(screen.getByRole('button', { name: 'Replace' }));
      await userEvent.type(screen.getByLabelText(`${service} API key`), 'sk-new');
      expect(screen.queryByText('The key was rejected.')).not.toBeInTheDocument();
      expect(screen.getByText('Not tested yet')).toBeInTheDocument();
    });

    it.each(['Cancel', 'Discard'])('%s brings back the verdict for the saved key', async (action) => {
      mockMutateAsync.mockResolvedValue({ ok: true, document_count: 0, detail: 'ok' });
      renderEditablePanel({ ...DRAFT_EMPTY_CREDS, ANTHROPIC_API_KEY: MASK });
      await waitFor(() => expect(screen.getByText('Connected')).toBeInTheDocument());
      await userEvent.click(screen.getByRole('button', { name: 'Replace' }));
      await userEvent.type(screen.getByLabelText('Anthropic API key'), 'sk-ant-new');
      expect(screen.getByText('Not tested yet')).toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: action }));
      expect(screen.getByText('Connected')).toBeInTheDocument();
      expect(screen.queryByText('Not tested yet')).not.toBeInTheDocument();
    });

    it.each([
      ['OpenAI', 'OPENAI_API_KEY', 'Cancel'],
      ['Anthropic', 'ANTHROPIC_API_KEY', 'Discard'],
    ])('the %s card keeps the saved key verdict apart from a tested edit', async (service, key, action) => {
      mockMutateAsync
        .mockResolvedValueOnce({ ok: true, document_count: 0, detail: 'ok' })
        .mockResolvedValueOnce({ ok: false, document_count: 0, detail: 'The key was rejected.' });
      renderEditablePanel({ ...DRAFT_EMPTY_CREDS, [key]: MASK });
      await waitFor(() => expect(screen.getByText('Connected')).toBeInTheDocument());
      await userEvent.click(screen.getByRole('button', { name: 'Replace' }));
      await userEvent.type(screen.getByLabelText(`${service} API key`), 'sk-bad');
      await userEvent.click(screen.getByRole('button', { name: `Test ${service}` }));
      await waitFor(() => expect(screen.getByText('The key was rejected.')).toBeInTheDocument());
      await userEvent.click(screen.getByRole('button', { name: action }));
      expect(screen.getByText('Connected')).toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: 'Replace' }));
      await userEvent.type(screen.getByLabelText(`${service} API key`), 'sk-other');
      expect(screen.getByText('Not tested yet')).toBeInTheDocument();
    });

    it('a cleared key says there is no key', async () => {
      mockMutateAsync.mockResolvedValue({ ok: false, document_count: 0, detail: 'The key was rejected.' });
      renderEditablePanel({ ...DRAFT_EMPTY_CREDS, ANTHROPIC_API_KEY: 'sk-ant-old' });
      await waitFor(() => expect(screen.getByText('The key was rejected.')).toBeInTheDocument());
      await userEvent.click(screen.getByRole('button', { name: 'Replace' }));
      expect(screen.queryByText('The key was rejected.')).not.toBeInTheDocument();
      expect(statusOf('Anthropic')).toHaveTextContent('No API key yet');
    });

    it('a test still running for the old key does not overwrite the reset', async () => {
      let settle: (value: unknown) => void = () => undefined;
      mockMutateAsync.mockImplementation(
        () => new Promise((resolve) => {
          settle = resolve;
        }),
      );
      renderEditablePanel({ ...DRAFT_EMPTY_CREDS, ANTHROPIC_API_KEY: 'sk-ant-old' });
      await waitFor(() => expect(screen.getByText('Testing…')).toBeInTheDocument());
      await userEvent.click(screen.getByRole('button', { name: 'Replace' }));
      await userEvent.type(screen.getByLabelText('Anthropic API key'), 'sk-ant-new');
      await act(async () => {
        settle({ ok: false, document_count: 0, detail: 'The key was rejected.' });
      });
      expect(screen.queryByText('The key was rejected.')).not.toBeInTheDocument();
      expect(screen.getByText('Not tested yet')).toBeInTheDocument();
    });
  });

  describe('the AI provider switch', () => {
    it('sends the global change, comparing list models the way they are saved', async () => {
      const { onChangeMany } = renderPanel(
        {
          ...SAVED_OPENAI,
          OCR_MODELS: ['gpt-6-luna', 'gpt-6.1-terra'],
          SEARCH_ANSWER_PROVIDER: 'anthropic',
          SEARCH_ANSWER_MODEL: 'claude-opus-5-5',
        },
        'main',
      );
      await userEvent.click(screen.getByRole('radio', { name: 'OpenAI' }));
      expect(onChangeMany).toHaveBeenCalledWith({
        SEARCH_ANSWER_PROVIDER: 'openai',
        SEARCH_ANSWER_MODEL: 'gpt-6.1-terra',
      });
    });

    it('says why the switch is locked when the provider list failed to load', () => {
      catalogueFailed = true;
      renderPanel(SAVED_OPENAI, 'main');
      expect(screen.getByRole('radio', { name: 'Anthropic' })).toBeDisabled();
      expect(screen.getByText(/provider list failed to load/)).toBeInTheDocument();
    });

    it('reviews the unsaved switch against the saved settings', () => {
      savedItems = settingItems(SAVED_OPENAI);
      renderPanel({ ...SAVED_OPENAI, SEARCH_ANSWER_PROVIDER: 'anthropic', SEARCH_ANSWER_MODEL: 'claude-opus-5-5' }, 'main');
      const row = screen.getByRole('rowheader', { name: 'Answer writer' }).closest('tr')!;
      expect(row).toHaveTextContent('gpt-6.1-terra');
      expect(row).toHaveTextContent('Claude Opus 5.5');
    });

    it('shows no review once the draft matches what is saved', () => {
      savedItems = settingItems(SAVED_OPENAI);
      renderPanel({ ...SAVED_OPENAI, OCR_MODELS: ['gpt-6-luna', 'gpt-6.1-terra'] }, 'main');
      expect(screen.queryByRole('table')).not.toBeInTheDocument();
    });
  });

  it('says the OpenAI key still serves embeddings when embeddings run on OpenAI', async () => {
    renderPanel({ ...DRAFT_OPENAI, EMBEDDING_PROVIDER: 'openai' });
    expect(screen.getByText(/Search indexing runs on OpenAI, so it needs this key even when answers come from another provider/)).toBeVisible();
  });

  it('says embeddings need the OpenAI key when only the AI steps run on Ollama', async () => {
    renderPanel(DRAFT_OLLAMA);
    expect(screen.getByText(/Search indexing runs on OpenAI, so it needs this key/)).toBeVisible();
  });

  it('does not claim embeddings for the OpenAI key when they run on Ollama', async () => {
    renderPanel({ ...DRAFT_OLLAMA, EMBEDDING_PROVIDER: 'ollama' });
    expect(screen.queryByText(/Search indexing runs on OpenAI/)).not.toBeInTheDocument();
  });
});
