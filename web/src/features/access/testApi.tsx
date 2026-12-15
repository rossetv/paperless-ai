/** A small in-memory API for the access screens' tests: real hooks and real requests, a fake `fetch`. */
import React from 'react';
import { render } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import type { ApiKey, User } from '../../api/types';

export interface Reply {
  status?: number;
  json?: unknown;
}

export type Handler = (body: unknown) => Reply;

export interface Call {
  method: string;
  path: string;
  body: unknown;
}

export interface FakeApi {
  calls: Call[];
  /** The body of the last call to `METHOD /path`, or `undefined` when there was none. */
  lastBody: (route: string) => unknown;
  count: (route: string) => number;
}

/** Answers `fetch` from a table keyed `METHOD /path`; anything not in it is a 404. */
export function fakeApi(routes: Record<string, Handler | Reply>): FakeApi {
  const calls: Call[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const method = init?.method ?? 'GET';
      const path = String(input);
      const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined;
      calls.push({ method, path, body });
      const route = routes[`${method} ${path}`];
      const reply: Reply = route === undefined ? { status: 404, json: { detail: 'Not found' } } : typeof route === 'function' ? route(body) : route;
      const status = reply.status ?? (reply.json === undefined ? 204 : 200);
      return Promise.resolve(
        new Response(reply.json === undefined ? null : JSON.stringify(reply.json), {
          status,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    }),
  );
  return {
    calls,
    lastBody: (route) => calls.filter((c) => `${c.method} ${c.path}` === route).at(-1)?.body,
    count: (route) => calls.filter((c) => `${c.method} ${c.path}` === route).length,
  };
}

export function user(overrides: Partial<User> = {}): User {
  return {
    id: 2,
    username: 'sam.rivera',
    display_name: 'Sam Rivera',
    email: 'sam@example.com',
    role: 'member',
    status: 'active',
    created_at: '2026-01-02T00:00:00Z',
    last_login_at: null,
    ...overrides,
  };
}

export const ADMIN = user({ id: 1, username: 'alex.morgan', display_name: 'Alex Morgan', email: 'alex@example.com', role: 'admin' });

export function key(overrides: Partial<ApiKey & { tokens_used_today: number; daily_token_quota: number }> = {}): ApiKey {
  return {
    id: 10,
    name: 'Shortcut on my phone',
    key_prefix: 'sk-pls-aF82C',
    scopes: ['api'],
    owner_id: 1,
    owner_name: 'Alex Morgan',
    created_at: '2026-01-12T00:00:00Z',
    expires_at: null,
    last_used_at: null,
    revoked_at: null,
    request_count: 0,
    ...overrides,
  };
}

/** Renders inside a fresh query cache and router. Who is signed in comes from the fake `GET /api/auth/me`. */
export function renderScreen(ui: React.ReactElement): void {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}
