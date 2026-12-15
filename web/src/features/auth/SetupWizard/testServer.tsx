/** The setup wizard's tests: real requests and hooks against a fake `fetch`, inside a router at `/setup`. */
import React from 'react';
import { render } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { queryKeys } from '../../../api/hooks';
import type { SettingItem, User } from '../../../api/types';
import type { Readiness } from '../../../api/readiness';
import { SetupWizard } from './SetupWizard';

export interface Reply {
  status?: number;
  json?: unknown;
}

export interface Call {
  route: string;
  body: unknown;
  headers: Record<string, string>;
}

/** Answers `fetch` from a table keyed `METHOD /path`; a function route sees the body; anything else is a 404. */
export function fakeServer(routes: Record<string, Reply | ((body: unknown) => Reply)>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const route = `${init?.method ?? 'GET'} ${String(input)}`;
      const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined;
      calls.push({ route, body, headers: { ...(init?.headers as Record<string, string> | undefined) } });
      const handler = routes[route];
      const reply = handler === undefined ? { status: 404, json: { detail: 'Not found' } } : typeof handler === 'function' ? handler(body) : handler;
      const status = reply.status ?? (reply.json === undefined ? 204 : 200);
      return Promise.resolve(
        new Response(reply.json === undefined ? null : JSON.stringify(reply.json), {
          status,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    }),
  );
  return calls;
}

export function bodiesOf(calls: Call[], route: string): unknown[] {
  return calls.filter((call) => call.route === route).map((call) => call.body);
}

export const ADMIN: User = {
  id: 1,
  username: 'alex.morgan',
  display_name: 'Alex Morgan',
  email: null,
  role: 'admin',
  status: 'active',
  created_at: '2026-03-01T09:00:00Z',
  last_login_at: null,
};

/** A checklist with every item done except the ones named. */
export function readiness(open: string[] = []): Readiness {
  const keys = ['admin', 'paperless_token', 'paperless_reachable', 'openai_key', 'pipeline_tags', 'index_built', 'embeddings_ready'];
  const items = keys.map((key) => ({ key, ok: !open.includes(key), message: `${key} message` }));
  return { ready: open.length === 0, missing: [], items };
}

export function setting(key: string, value: string | null, extra: Partial<SettingItem> = {}): SettingItem {
  return { key, value, source: value === null ? 'default' : 'database', is_secret: false, requires_reindex: false, default_value: null, ...extra };
}

/** A fresh server: Paperless at its default address, no secrets set, OpenAI for everything. */
export const FRESH_SETTINGS: SettingItem[] = [
  setting('PAPERLESS_URL', null, { default_value: 'http://paperless:8000' }),
  setting('PAPERLESS_TOKEN', null, { is_secret: true }),
  setting('ALLOW_INSECURE_HTTP', null, { default_value: 'false' }),
  setting('LLM_PROVIDER', null, { default_value: 'openai' }),
  setting('OPENAI_API_KEY', null, { is_secret: true }),
  setting('ANTHROPIC_API_KEY', null, { is_secret: true }),
  setting('OLLAMA_BASE_URL', null, { default_value: 'http://localhost:11434' }),
  setting('EMBEDDING_PROVIDER', null, { default_value: 'openai' }),
];

/** Renders the wizard at `/setup`, with the app root showing "Home"; `needed` seeds the setup status the gate read. */
export function renderWizard({ needed = true, me }: { needed?: boolean; me?: User } = {}): QueryClient {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  client.setQueryData(queryKeys.setupStatus(), { needed });
  if (me !== undefined) client.setQueryData(queryKeys.me(), { user: me });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/setup']}>
        <Routes>
          <Route path="/setup" element={<SetupWizard />} />
          <Route path="/" element={<p>Home</p>} />
          <Route path="/index" element={<p>Index page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return client;
}
