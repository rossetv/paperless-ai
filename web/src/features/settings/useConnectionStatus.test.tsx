import React from 'react';
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { servicesOf, useConnectionStatus } from './useConnectionStatus';
import type { Service } from './useConnectionStatus';
import type { SettingsDraft } from './fieldModel';

// Matches SECRET_MASK in settings_routes.py.
const MASK = '********';

const SAVED: SettingsDraft = {
  PAPERLESS_URL: 'http://paperless.lan:8000',
  PAPERLESS_TOKEN: MASK,
  OPENAI_API_KEY: MASK,
  ANTHROPIC_API_KEY: '',
  OLLAMA_BASE_URL: 'http://ollama.lan:11434/v1/',
};

type Reply = { ok: boolean; document_count?: number; detail?: string } | { status: number; detail: string };

/** Answers each probe with `reply`, and keeps every body sent. */
function fakeProbe(reply: (body: Record<string, unknown>) => Reply | Promise<Reply>): Record<string, unknown>[] {
  const bodies: Record<string, unknown>[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
      bodies.push(body);
      const answer = await reply(body);
      const status = 'status' in answer ? answer.status : 200;
      const json = 'status' in answer ? { detail: answer.detail } : { document_count: 0, detail: '', ...answer };
      return new Response(JSON.stringify(json), { status, headers: { 'Content-Type': 'application/json' } });
    }),
  );
  return bodies;
}

function renderStatus(values: SettingsDraft, autoTest: Service[] = [], savedSecrets: Record<string, string> = {}) {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  const wrapper = ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return renderHook(({ draft }: { draft: SettingsDraft }) => useConnectionStatus(draft, savedSecrets, autoTest), {
    wrapper,
    initialProps: { draft: values },
  });
}

afterEach(() => vi.unstubAllGlobals());

describe('useConnectionStatus', () => {
  it('counts Paperless documents and says Connected for a provider', async () => {
    fakeProbe((body) => (body['service'] === 'paperless' ? { ok: true, document_count: 1204 } : { ok: true }));
    const { result } = renderStatus(SAVED);
    act(() => void result.current.test('paperless'));
    act(() => void result.current.test('openai'));
    await waitFor(() => expect(result.current.status('paperless').label).toBe('Connected · 1,204 documents'));
    expect(result.current.status('openai')).toEqual({ tone: 'ok', label: 'Connected' });
  });

  it('shows the reason a probe failed, whether refused or answered with an error', async () => {
    fakeProbe((body) =>
      body['service'] === 'paperless'
        ? { ok: false, detail: 'Paperless rejected the access token (401).' }
        : { status: 502, detail: 'The provider did not answer.' },
    );
    const { result } = renderStatus(SAVED);
    act(() => void result.current.test('paperless'));
    act(() => void result.current.test('openai'));
    await waitFor(() => expect(result.current.status('paperless').label).toMatch(/rejected the access token/));
    await waitFor(() => expect(result.current.status('openai')).toEqual({ tone: 'err', label: 'The provider did not answer.' }));
  });

  it('tests a saved secret without sending it, and a typed one by sending it', async () => {
    const bodies = fakeProbe(() => ({ ok: true }));
    const { result, rerender } = renderStatus(SAVED);
    act(() => void result.current.test('paperless'));
    act(() => void result.current.test('openai'));
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[0]).toMatchObject({ service: 'paperless', paperless_token: '' });
    expect(bodies[1]).not.toHaveProperty('openai_api_key');
    rerender({ draft: { ...SAVED, OPENAI_API_KEY: 'sk-sample' } });
    act(() => void result.current.test('openai'));
    await waitFor(() => expect(bodies[2]).toMatchObject({ service: 'openai', openai_api_key: 'sk-sample' }));
  });

  it('sends the unsaved plain-HTTP choice with Paperless and Ollama, and nothing when it is not in the draft', async () => {
    const bodies = fakeProbe(() => ({ ok: true }));
    const { result, rerender } = renderStatus(SAVED);
    act(() => void result.current.test('ollama'));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).not.toHaveProperty('allow_insecure_http');
    rerender({ draft: { ...SAVED, ALLOW_INSECURE_HTTP: true } });
    act(() => void result.current.test('paperless'));
    act(() => void result.current.test('ollama'));
    await waitFor(() => expect(bodies).toHaveLength(3));
    expect(bodies.slice(1).map((body) => body['allow_insecure_http'])).toEqual([true, true]);
  });

  it('tests only the configured services it is asked to on opening', async () => {
    vi.useFakeTimers();
    try {
      const bodies = fakeProbe(() => ({ ok: true }));
      renderStatus({ ...SAVED, OLLAMA_BASE_URL: '' }, ['paperless', 'anthropic', 'ollama']);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1000);
      });
      expect(bodies.map((body) => body['service'])).toEqual(['paperless']);
    } finally {
      vi.useRealTimers();
    }
  });

  it('says a key or address is missing, and never tests without one', () => {
    const bodies = fakeProbe(() => ({ ok: true }));
    const { result } = renderStatus({ ...SAVED, OLLAMA_BASE_URL: '' });
    act(() => void result.current.test('anthropic'));
    expect(result.current.status('anthropic')).toEqual({ tone: 'off', label: 'No API key yet' });
    expect(result.current.status('ollama')).toEqual({ tone: 'off', label: 'No address yet' });
    expect(bodies).toHaveLength(0);
  });

  it('reads an edit as untested, and brings the stored verdict back when it is undone', async () => {
    fakeProbe(() => ({ ok: true }));
    const { result, rerender } = renderStatus(SAVED);
    act(() => void result.current.test('openai'));
    await waitFor(() => expect(result.current.status('openai').tone).toBe('ok'));
    rerender({ draft: { ...SAVED, OPENAI_API_KEY: 'sk-other' } });
    expect(result.current.status('openai').label).toBe('Not tested yet');
    rerender({ draft: SAVED });
    expect(result.current.status('openai').tone).toBe('ok');
  });

  it('lets only the latest test of the same values set the verdict', async () => {
    const answers: ((reply: Reply) => void)[] = [];
    fakeProbe(() => new Promise<Reply>((resolve) => answers.push(resolve)));
    const { result } = renderStatus(SAVED);
    act(() => void result.current.test('openai'));
    act(() => void result.current.test('openai'));
    await waitFor(() => expect(answers).toHaveLength(2));
    await act(async () => answers[1]?.({ ok: true }));
    await waitFor(() => expect(result.current.status('openai').tone).toBe('ok'));
    await act(async () => answers[0]?.({ ok: false, detail: 'Old answer' }));
    expect(result.current.status('openai').tone).toBe('ok');
  });

  it('keeps a key tested and then saved as Connected under the mask', async () => {
    fakeProbe(() => ({ ok: true }));
    const typed = { ...SAVED, ANTHROPIC_API_KEY: 'sk-ant-new' };
    const client = new QueryClient();
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result, rerender } = renderHook(
      ({ draft, secrets }: { draft: SettingsDraft; secrets: Record<string, string> }) => useConnectionStatus(draft, secrets, []),
      { wrapper, initialProps: { draft: typed, secrets: {} } },
    );
    act(() => void result.current.test('anthropic'));
    await waitFor(() => expect(result.current.status('anthropic').tone).toBe('ok'));
    rerender({ draft: { ...SAVED, ANTHROPIC_API_KEY: MASK }, secrets: { ANTHROPIC_API_KEY: 'sk-ant-new' } });
    expect(result.current.status('anthropic').tone).toBe('ok');
  });
});

describe('servicesOf', () => {
  it('leaves out a provider nothing runs on when only the plaintext-HTTP toggle changed', () => {
    expect(servicesOf(['ALLOW_INSECURE_HTTP'], ['openai'])).toEqual(['paperless']);
    expect(servicesOf(['ALLOW_INSECURE_HTTP'], ['openai', 'ollama'])).toEqual(['paperless', 'ollama']);
  });
});
