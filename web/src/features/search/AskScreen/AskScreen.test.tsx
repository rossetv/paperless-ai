import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, RouterProvider, Routes, createMemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import type { StreamEvent } from '../../../api/types';
import type { AskResponse, AskSource } from '../../../api/ask';

vi.mock('../../../api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/client')>()),
  streamSearch: vi.fn(),
  parseNdjson: vi.fn(),
  request: vi.fn(),
  getStats: vi.fn(() => Promise.resolve({ document_count: 2421, last_reconcile_at: lastReconcile })),
}));

let recentSearches: Array<{ query: string; created_at: string }> = [];
let indexStatus: { rebuilding?: string | null; sync_progress?: { done: number; total: number | null } | null } | undefined;
let indexedDocuments: number | undefined = 2421;
let lastReconcile: string | null = null;
let role = 'member';
let setupReady = true;
let failingKeys: string[] = [];

vi.mock('../../../api/hooks', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/hooks')>()),
  useStats: () => ({ data: indexedDocuments === undefined ? undefined : { document_count: indexedDocuments, last_reconcile_at: lastReconcile } }),
  useFacets: () => ({
    data: {
      tags: [{ id: 3, name: 'Receipt' }],
      correspondents: [{ id: 1, name: 'Acme Energy', count: 12 }],
      document_types: [],
    },
  }),
  useRecentSearches: () => ({ data: { searches: recentSearches } }),
  useDocument: (id: number | null) => ({ data: id === 7 ? { title: 'Electricity bill March 2026' } : undefined }),
  useIndexStatus: () => ({ data: indexStatus }),
  useMe: () => ({ data: { user: { id: 1, role } } }),
}));

vi.mock('../../../api/readiness', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/readiness')>()),
  useReadiness: ({ enabled = true }: { enabled?: boolean } = {}) => ({
    data: enabled
      ? { ready: setupReady, missing: [], items: failingKeys.map((key) => ({ key, ok: false, message: '' })) }
      : undefined,
  }),
}));

import { ApiError, Unauthenticated, parseNdjson, request, streamSearch } from '../../../api/client';
import { AskScreen } from './AskScreen';

const mockStream = streamSearch as ReturnType<typeof vi.fn>;
const mockParse = parseNdjson as ReturnType<typeof vi.fn>;
const mockRequest = request as ReturnType<typeof vi.fn>;

const BILL: AskSource = {
  document_id: 7,
  title: 'Electricity bill March 2026',
  correspondent: 'Acme Energy',
  document_type: null,
  created: '2026-03-01',
  tags: [],
  snippet: 'Your electricity bill',
  score: 0.9,
  paperless_url: '',
  relevance_tier: 'strong',
  passages: [{ text: 'Total due 120.00 EUR.', page_hint: 1 }],
};

function answer(overrides: Partial<AskResponse> = {}): AskResponse {
  return {
    answer: 'The bill was 120.00 EUR [7].',
    sources: [BILL],
    plan: { specs: [] },
    stats: { llm_calls: 1, latency_ms: 1800, refined: false },
    trace: { phases: [] },
    cost: { tokens: { prompt: 0, completion: 0, reasoning: 0, total: 0 }, usd: 0, local: false, llm_calls: 1 },
    outcome_kind: 'answered',
    answer_status: 'direct',
    ...overrides,
  } as AskResponse;
}

function answers(...results: AskResponse[]): void {
  mockStream.mockResolvedValue({ body: {} } as Response);
  for (const result of results) {
    mockParse.mockImplementationOnce(() =>
      (async function* (): AsyncGenerator<StreamEvent> {
        yield { type: 'result', seq: 1, result } as StreamEvent;
      })(),
    );
  }
}

function sentBodies(): Array<{ query: string; history?: unknown; read_limit?: number; filters: { document_ids?: number[]; tag_ids?: number[] } }> {
  return mockStream.mock.calls.map((call) => call[0]);
}

let client: QueryClient;
let opened: { search: string; state: unknown } | null;

function DocumentProbe(): React.ReactElement {
  const location = useLocation();
  opened = { search: `${location.pathname}${location.search}`, state: location.state };
  return <p>document page</p>;
}

let go: (to: string) => void = () => undefined;

function Url(): React.ReactElement {
  const location = useLocation();
  go = useNavigate();
  return <output data-testid="url">{location.search}</output>;
}

function screenAt(url: string): React.ReactElement {
  return (
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route
            path="/"
            element={
              <>
                <AskScreen />
                <Url />
              </>
            }
          />
          <Route path="/document/:id" element={<DocumentProbe />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

function renderAsk(url = '/') {
  const view = render(screenAt(url));
  return { ...view, again: () => view.rerender(screenAt(url)) };
}

async function ask(question: string, field = 'Ask a question'): Promise<void> {
  const user = userEvent.setup();
  await user.type(screen.getByRole('textbox', { name: field }), `${question}{Enter}`);
}

// The live region says what the screen says, so text queries read the screen, not it.
configure({ defaultIgnore: 'script, style, [aria-live]' });

beforeEach(() => {
  indexedDocuments = 2421;
  lastReconcile = null;
  mockStream.mockReset();
  mockParse.mockReset();
  mockRequest.mockReset();
  mockRequest.mockImplementation((url: string) =>
    url.endsWith('/api/suggestions')
      ? Promise.resolve({
          suggestions: [{ question: 'What was the last thing Acme Energy sent me?', kind: 'correspondent', count: 12 }],
        })
      : Promise.reject(new Error(`unexpected ${url}`)),
  );
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(['auth', 'me'], { user: { id: 1 } });
  opened = null;
  recentSearches = [];
  indexStatus = undefined;
  role = 'member';
  setupReady = true;
  failingKeys = [];
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** Makes the screen a touch screen, as a phone is. */
function coarsePointer(): void {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query === '(pointer: coarse)',
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
}

const PARTIAL_SET: Partial<AskResponse> = {
  answer_status: 'partial',
  coverage: { matched: 812, read: 300, basis: 'filters' },
  continuation: { read_limit: 812, remaining: 512, reason: 'limit' },
};

const INDEX_BUILDING: Partial<AskResponse> = { outcome_kind: 'no_match', no_match_reason: 'index_building', answer: '', sources: [] };

describe('AskScreen', () => {
  it('starts with one heading and questions drawn from the archive, which ask when chosen', async () => {
    answers(answer());
    renderAsk();
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /Acme Energy/ }));
    expect(screen.getByTestId('url')).toHaveTextContent(/\?q=.*Acme\+Energy/);
    expect(sentBodies()[0]?.query).toMatch(/Acme Energy/);
  });

  it('leaves the field where it rests on arrival, and moves it only once a question is asked', async () => {
    answers(answer());
    renderAsk();
    const bar = screen.getByRole('search', { name: 'Ask' });
    await screen.findByRole('button', { name: /Acme Energy/ });
    expect(bar.className).not.toMatch(/moving/);
    await ask('How much was the bill?');
    expect(screen.getByRole('search', { name: 'Ask' }).className).toMatch(/moving/);
  });

  it('names the sender the server gives for an idea drawn from a recent document', async () => {
    mockRequest.mockImplementation((url: string) =>
      url.endsWith('/api/suggestions')
        ? Promise.resolve({
            suggestions: [
              { question: 'What does “Pension statement 2019” say?', kind: 'recent', sender: 'Westbrook Pensions', count: null },
            ],
          })
        : Promise.reject(new Error(`unexpected ${url}`)),
    );
    renderAsk();
    const idea = await screen.findByRole('button', { name: /Pension statement 2019/ });
    expect(idea).toHaveTextContent('What does “Pension statement 2019” say?');
    expect(idea).toHaveTextContent('Westbrook Pensions');
  });

  it('offers questions about the document, not the archive, when arriving to ask about one', async () => {
    answers(answer());
    renderAsk('/?doc=7');
    expect(screen.getByRole('textbox', { name: 'Ask about this document' })).toHaveFocus();
    const idea = await screen.findByRole('button', { name: 'What is this document about?' });
    expect(screen.queryByRole('button', { name: /Acme Energy/ })).not.toBeInTheDocument();
    await userEvent.setup().click(idea);
    await waitFor(() => expect(sentBodies()[0]?.filters.document_ids).toEqual([7]));
  });

  it('says the index is being rebuilt instead of counting its documents', () => {
    indexStatus = { rebuilding: '2026-12-15T10:00:00Z' };
    renderAsk();
    expect(screen.getAllByText(/Rebuilding the index/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/2,421 documents/)).not.toBeInTheDocument();
  });

  it('says the first read of the documents is under way, with its count, and keeps the field open', () => {
    indexedDocuments = 12;
    indexStatus = { rebuilding: null, sync_progress: { done: 12, total: 40 } };
    renderAsk();
    expect(screen.getAllByText(/Reading your documents for the first time · 12 of 40 documents/).length).toBeGreaterThan(0);
    expect(screen.getByRole('textbox', { name: /ask/i })).toBeEnabled();
    expect(screen.queryByText(/Finish setup/)).not.toBeInTheDocument();
  });

  it('says the first read is under way without numbers while the total is unknown', () => {
    indexedDocuments = 0;
    indexStatus = { rebuilding: null, sync_progress: { done: 0, total: null } };
    renderAsk();
    expect(screen.getAllByText('Reading your documents for the first time').length).toBeGreaterThan(0);
  });

  it('points an admin with setup left to finish it, and nobody else', () => {
    role = 'admin';
    setupReady = false;
    failingKeys = ['openai_key'];
    const { unmount } = renderAsk();
    expect(screen.getByRole('link', { name: 'Finish setup' })).toHaveAttribute('href', '/setup');
    unmount();
    role = 'member';
    renderAsk();
    expect(screen.queryByRole('link', { name: 'Finish setup' })).not.toBeInTheDocument();
  });

  it('says nothing of setup while a configured Paperless is only unreachable', () => {
    role = 'admin';
    setupReady = false;
    failingKeys = ['paperless_reachable', 'pipeline_tags'];
    renderAsk();
    expect(screen.queryByRole('link', { name: 'Finish setup' })).not.toBeInTheDocument();
  });

  it('says nothing of setup while the first sync is still running', () => {
    role = 'admin';
    setupReady = false;
    failingKeys = ['index_built', 'embeddings_ready'];
    renderAsk();
    expect(screen.queryByRole('link', { name: 'Finish setup' })).not.toBeInTheDocument();
  });

  it('asks again without filters the server would not take, never showing its words', async () => {
    mockStream.mockRejectedValue(new ApiError(422, undefined, 'date_from must not be after date_to'));
    renderAsk('/?q=total&tag=3');
    expect(await screen.findByText(/can't be used together/)).toBeInTheDocument();
    expect(screen.queryByText(/date_from/)).not.toBeInTheDocument();
    answers(answer());
    await userEvent.setup().click(screen.getByRole('button', { name: 'Ask without filters' }));
    await waitFor(() => expect(sentBodies()[1]?.filters.tag_ids).toEqual([]));
  });

  it('asks the typed question and shows the answer with its sources beside it', async () => {
    answers(answer());
    renderAsk();
    await ask('How much was the bill?');
    expect(await screen.findByText(/Answered from 1 document in 1.8 s/)).toBeInTheDocument();
    const sources = screen.getByRole('region', { name: 'Sources' });
    expect(within(sources).getByText('Total due 120.00 EUR.')).toBeInTheDocument();
  });

  it('shows no sources for an answer the documents did not hold', async () => {
    answers(answer({ answer_status: 'not_found', answer: 'Your documents do not say.' }));
    renderAsk();
    await ask('What is the wifi password?');
    const turn = screen.getByRole('article', { name: 'What is the wifi password?' });
    expect(await within(turn).findByText('Not found in your documents')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Sources' })).toBeNull();
  });

  it('opens a source at its citation, with the cited passages, without asking again', async () => {
    answers(answer());
    renderAsk();
    await ask('How much was the bill?');
    const user = userEvent.setup();
    const sources = await screen.findByRole('region', { name: 'Sources' });
    await user.click(within(sources).getByRole('button', { name: /Electricity bill March 2026/ }));
    expect(opened?.search).toBe('/document/7?q=How+much+was+the+bill%3F&cite=1');
    expect(opened?.state).toEqual({ passages: [{ text: 'Total due 120.00 EUR.', page_hint: 1 }], openedFromAnswer: true });
    expect(mockStream).toHaveBeenCalledTimes(1);
  });

  it('sends a follow-up with the thread as history and keeps the first answer on screen', async () => {
    answers(answer(), answer({ answer: 'It was paid by direct debit [7].' }));
    renderAsk();
    await ask('How much was the bill?');
    await screen.findByText(/Answered from 1 document/);
    await ask('How was it paid?', 'Ask a follow-up');

    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(2));
    expect(sentBodies()[1]?.history).toEqual([{ question: 'How much was the bill?', answer: 'The bill was 120.00 EUR [7].' }]);
    expect(screen.getByRole('heading', { name: 'How much was the bill?' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'How was it paid?' })).toBeInTheDocument();
    expect(screen.getByTestId('url')).toHaveTextContent('?q=How+was+it+paid%3F');
  });

  it('never takes an earlier answer off the screen while a follow-up starts, so the page keeps its place', async () => {
    answers(answer(), answer({ answer: 'It was paid by direct debit [7].' }));
    const { container } = renderAsk();
    await ask('How much was the bill?');
    await screen.findByText(/Answered from 1 document/);
    const gone: string[] = [];
    const watch = new MutationObserver((records) => {
      for (const record of records) record.removedNodes.forEach((node) => gone.push(node.textContent ?? ''));
    });
    watch.observe(container, { childList: true, subtree: true });
    await ask('How was it paid?', 'Ask a follow-up');
    await screen.findByRole('heading', { name: 'How was it paid?' });
    watch.takeRecords().forEach((record) => record.removedNodes.forEach((node) => gone.push(node.textContent ?? '')));
    watch.disconnect();
    expect(gone.filter((text) => text.includes('120.00'))).toEqual([]);
  });

  it('keeps the earlier answers on screen when a follow-up is answered before the link takes its question', async () => {
    answers(answer());
    let answered = false;
    mockParse.mockImplementationOnce(() =>
      (async function* (): AsyncGenerator<StreamEvent> {
        try {
          yield { type: 'result', seq: 1, result: answer({ answer: 'It was paid by direct debit [7].' }) } as StreamEvent;
        } finally {
          answered = true;
        }
      })(),
    );
    // The app's router moves the link a moment after a follow-up starts, so an answer from the day's cache can finish first.
    const router = createMemoryRouter([{ path: '/', element: <AskScreen /> }]);
    const { container } = render(
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );
    await ask('How much was the bill?');
    await screen.findByText(/Answered from 1 document/);
    let moveLink = (): void => undefined;
    const navigate = router.navigate.bind(router) as (...args: unknown[]) => Promise<void>;
    router.navigate = ((...args: unknown[]) =>
      new Promise<void>((resolve) => {
        moveLink = () => void navigate(...args).then(resolve);
      })) as typeof router.navigate;
    const gone: string[] = [];
    const take = (records: MutationRecord[]): void => {
      for (const record of records) record.removedNodes.forEach((node) => gone.push(node.textContent ?? ''));
    };
    const watch = new MutationObserver(take);
    watch.observe(container, { childList: true, subtree: true });
    await ask('How was it paid?', 'Ask a follow-up');
    await waitFor(() => expect(answered).toBe(true));
    act(() => moveLink());
    await waitFor(() => expect(router.state.location.search).toBe('?q=How+was+it+paid%3F'));
    expect(screen.getAllByText(/Answered from 1 document/)).toHaveLength(2);
    take(watch.takeRecords());
    watch.disconnect();
    expect(gone.filter((text) => text.includes('120.00'))).toEqual([]);
  });

  it('opening the last earlier question after a failed follow-up shows that question alone', async () => {
    answers(answer());
    renderAsk();
    await ask('How much was the bill?');
    await screen.findByText(/Answered from 1 document/);
    mockStream.mockRejectedValueOnce(new ApiError(500));
    await ask('How was it paid?', 'Ask a follow-up');
    await screen.findByText('The search did not finish.');
    act(() => go('/'));
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'How was it paid?' })).toBeNull());

    // The failed turn would be drawn for one render only, so what is drawn and taken away is watched.
    const gone: string[] = [];
    const take = (records: MutationRecord[]): void => {
      for (const record of records) record.removedNodes.forEach((node) => gone.push(node.textContent ?? ''));
    };
    const watch = new MutationObserver(take);
    watch.observe(document.body, { childList: true, subtree: true });
    act(() => go('/?q=How+much+was+the+bill%3F'));
    take(watch.takeRecords());
    watch.disconnect();
    expect(gone.filter((text) => text.includes('How was it paid?'))).toEqual([]);
  });

  it('asks the current question again as a new turn', async () => {
    answers(answer(), answer({ answer: 'Still 120.00 EUR [7].' }));
    renderAsk();
    await ask('How much was the bill?');
    await screen.findByText(/Answered from 1 document/);
    await ask('How much was the bill?', 'Ask a follow-up');

    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(2));
    expect(sentBodies()[1]?.history).toEqual([{ question: 'How much was the bill?', answer: 'The bill was 120.00 EUR [7].' }]);
    expect(await screen.findAllByRole('heading', { name: 'How much was the bill?' })).toHaveLength(2);
    expect(screen.getByRole('textbox', { name: 'Ask a follow-up' })).toHaveValue('');
  });

  it('keeps an answer that is still coming when a follow-up is typed, and sends it only once the answer is in', async () => {
    let finish = (): void => undefined;
    mockStream.mockResolvedValue({ body: {} } as Response);
    mockParse
      .mockImplementationOnce(() =>
        (async function* (): AsyncGenerator<StreamEvent> {
          yield { type: 'result', seq: 1, result: answer() } as StreamEvent;
        })(),
      )
      .mockImplementationOnce(() =>
        (async function* (): AsyncGenerator<StreamEvent> {
          await new Promise<void>((resolve) => {
            finish = resolve;
          });
          yield { type: 'result', seq: 1, result: answer({ answer: 'By direct debit [7].' }) } as StreamEvent;
        })(),
      );
    renderAsk();
    await ask('How much was the bill?');
    await screen.findByText(/Answered from 1 document/);
    await ask('How was it paid?', 'Ask a follow-up');
    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(2));

    await ask('When is the next one due?', 'Ask a follow-up');
    expect(mockStream).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('textbox', { name: 'Ask a follow-up' })).toHaveValue('When is the next one due?');
    expect(screen.queryByRole('button', { name: 'Ask' })).toBeNull();
    expect(screen.getByRole('textbox', { name: 'Ask a follow-up' })).toHaveAccessibleDescription(/once this answer is in/);

    finish();
    await waitFor(() => expect(screen.getAllByText(/Answered from 1 document/)).toHaveLength(2));
    expect(screen.getByRole('heading', { name: 'How was it paid?' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Ask' })).toBeEnabled();
  });

  it('stops an answer that does not come, and asks the question again', async () => {
    mockStream.mockResolvedValue({ body: {} } as Response);
    mockParse
      .mockImplementationOnce(() =>
        (async function* (): AsyncGenerator<StreamEvent> {
          await new Promise<void>(() => {});
          yield undefined as never;
        })(),
      )
      .mockImplementationOnce(() =>
        (async function* (): AsyncGenerator<StreamEvent> {
          yield { type: 'result', seq: 1, result: answer() } as StreamEvent;
        })(),
      );
    const user = userEvent.setup();
    renderAsk();
    await ask('How much was the bill?');
    await user.click(await screen.findByRole('button', { name: 'Stop answering' }));

    expect(await screen.findByText('Stopped')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Stop answering' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Ask again' }));
    expect(await screen.findByText(/Answered from 1 document/)).toBeInTheDocument();
    expect(mockStream).toHaveBeenCalledTimes(2);
    expect(sentBodies()[1]?.query).toBe('How much was the bill?');
  });

  it('reads the rest of the newest answer in place, as the same turn', async () => {
    answers(answer(PARTIAL_SET), answer({ answer_status: 'direct', coverage: { matched: 812, read: 812, basis: 'filters' } }));
    renderAsk('/?q=gas');
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Read the other 512' }));
    expect(await screen.findByText(/Answered from 1 document/)).toBeInTheDocument();
    expect(sentBodies()[1]).toMatchObject({ query: 'gas', read_limit: 812 });
    expect(sentBodies()[1]?.history).toBeUndefined();
    expect(screen.getAllByRole('article')).toHaveLength(1);
    expect(screen.getByTestId('url')).toHaveTextContent('?q=gas');
  });

  it('holds the turn at its height while reading the rest in place, and lets it go once the answer is in', async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    answers(answer(PARTIAL_SET));
    mockParse.mockImplementationOnce(() =>
      (async function* (): AsyncGenerator<StreamEvent> {
        await gate;
        yield { type: 'result', seq: 1, result: answer() } as StreamEvent;
      })(),
    );
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 600, 640));
    renderAsk('/?q=gas');
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Read the other 512' }));

    expect(screen.getByRole('article')).toHaveStyle({ minHeight: '640px' });
    release();
    await screen.findByText(/Answered from 1 document/);
    await waitFor(() => expect(screen.getByRole('article').style.minHeight).toBe(''));
  });

  it('keeps reading as many documents when reading the rest is stopped and asked again', async () => {
    answers(answer(PARTIAL_SET));
    mockParse
      .mockImplementationOnce(() =>
        (async function* (): AsyncGenerator<StreamEvent> {
          await new Promise<void>(() => {});
          yield undefined as never;
        })(),
      )
      .mockImplementationOnce(() =>
        (async function* (): AsyncGenerator<StreamEvent> {
          yield { type: 'result', seq: 1, result: answer() } as StreamEvent;
        })(),
      );
    const user = userEvent.setup();
    renderAsk('/?q=gas');
    await user.click(await screen.findByRole('button', { name: 'Read the other 512' }));
    await user.click(await screen.findByRole('button', { name: 'Stop answering' }));
    await user.click(await screen.findByRole('button', { name: 'Ask again' }));
    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(3));
    expect(sentBodies()[2]).toMatchObject({ query: 'gas', read_limit: 812 });
  });

  it('reads the rest of an earlier answer as a new turn at the end', async () => {
    answers(answer(PARTIAL_SET), answer(), answer());
    const user = userEvent.setup();
    renderAsk('/?q=gas');
    await screen.findByRole('button', { name: 'Read the other 512' });
    await ask('And the due date?', 'Ask a follow-up');
    await screen.findByText(/Answered from 1 document/);
    await user.click(within(screen.getByRole('article', { name: 'gas' })).getByRole('button', { name: 'Read the other 512' }));
    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(3));
    expect(sentBodies()[2]).toMatchObject({ query: 'gas', read_limit: 812 });
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(3));
  });

  it('asks a follow-up opened from a link on its own, as the start of a new thread', async () => {
    answers(answer());
    renderAsk('/?q=How+was+it+paid%3F');
    await screen.findByText(/Answered from 1 document/);
    expect(mockStream).toHaveBeenCalledTimes(1);
    expect(sentBodies()[0]?.history).toBeUndefined();
    expect(screen.getAllByRole('article')).toHaveLength(1);
  });

  it('keeps a question to the document in the link, until the chip is cleared', async () => {
    answers(answer(), answer());
    renderAsk('/?doc=7');
    expect(screen.getByText('Electricity bill March 2026')).toBeInTheDocument();
    await ask('What is the total due?', 'Ask about this document');
    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(1));
    expect(sentBodies()[0]?.filters.document_ids).toEqual([7]);

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Ask about every document again' }));
    expect(screen.getByRole('textbox', { name: 'Ask a follow-up' })).toBeInTheDocument();
  });

  it('shows the index-not-ready state when the index is still being built', async () => {
    mockStream.mockRejectedValue(new ApiError(503));
    renderAsk('/?q=bill');
    expect(await screen.findByText('The index is initialising.')).toBeInTheDocument();
  });

  it('sends the person to sign in when the session has ended', async () => {
    mockStream.mockRejectedValue(new Unauthenticated());
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    renderAsk('/?q=bill');
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ['auth', 'me'] }));
    expect(screen.getByRole('heading', { level: 1, name: 'Ask your documents' })).toBeInTheDocument();
  });

  it('shows the kept thread again on return, without asking again', async () => {
    answers(answer());
    const first = renderAsk();
    await ask('How much was the bill?');
    await screen.findByText(/Answered from 1 document/);
    first.unmount();

    renderAsk('/?q=How+much+was+the+bill%3F');
    expect(await screen.findByText(/Answered from 1 document/)).toBeInTheDocument();
    expect(mockStream).toHaveBeenCalledTimes(1);
  });

  it('announces a search stopped by the index as not searchable yet, not as not found', async () => {
    answers(answer({ outcome_kind: 'no_match', no_match_reason: 'index_building', answer: '', sources: [] }));
    const { container } = renderAsk();
    await ask('How much was the bill?');
    await screen.findByText(/still being read|being rebuilt/);
    const live = container.querySelector('p[aria-live="polite"]');
    expect(live).toHaveTextContent('Not searchable yet');
  });

  it('announces a reply that cites no document as the screen shows it, not as an answer with sources', async () => {
    answers(answer({ answer: 'That is too broad to search for.', sources: [] }));
    const { container } = renderAsk();
    await ask('stuff');
    await waitFor(() => expect(container.querySelector('p[aria-live="polite"]')).toHaveTextContent('Replied · no documents cited'));
  });

  it('announces a reply with sources as an answer even when its count says none', async () => {
    answers(answer({ coverage: { matched: 1, read: 1, basis: 'mixed', relevant: 0, unconfirmed: 0 } }));
    const { container } = renderAsk();
    await ask('stuff');
    await waitFor(() => expect(container.querySelector('p[aria-live="polite"]')).toHaveTextContent('Answered from 1 document'));
  });

  it('announces as many documents as the screen says the answer came from, when none is shown as a source', async () => {
    answers(answer({ sources: [], coverage: { matched: 5, read: 5, basis: 'mixed', relevant: 5, unconfirmed: 0 } }));
    const { container } = renderAsk();
    await ask('What did the receipts come to?');
    expect(await screen.findByText(/Answered from 5 documents/)).toBeInTheDocument();
    expect(container.querySelector('p[aria-live="polite"]')).toHaveTextContent('Answered from 5 documents');
  });

  it('announces a partial answer that cites documents as the screen shows it', async () => {
    answers(answer({ answer_status: 'partial', coverage: { matched: 9, read: 9, basis: 'filters' } }));
    const { container } = renderAsk();
    await ask('the bills');
    expect(await screen.findByText(/^Partly answered from 1 document/)).toBeInTheDocument();
    expect(container.querySelector('p[aria-live="polite"]')).toHaveTextContent('Partly answered from 1 document');
  });

  it('announces a partial answer that read nothing as not answered yet, as the screen shows it', async () => {
    answers(answer({ answer_status: 'partial', sources: [], coverage: { matched: 9, read: 0, basis: 'filters' } }));
    const { container } = renderAsk();
    await ask('the bills');
    expect(await screen.findByText('Not answered yet')).toBeInTheDocument();
    expect(container.querySelector('p[aria-live="polite"]')).toHaveTextContent('Not answered yet');
  });

  it('announces a question that needs more detail in the words the screen shows', async () => {
    answers(answer({ outcome_kind: 'clarify', answer: 'Which bill do you mean?', sources: [] }));
    const { container } = renderAsk();
    await ask('the bill');
    const turn = screen.getByRole('article', { name: 'the bill' });
    expect(await within(turn).findByText('Needs a little more detail')).toBeInTheDocument();
    expect(container.querySelector('p[aria-live="polite"]')).toHaveTextContent('Needs a little more detail');
  });

  it('asks a recent question again from the start', async () => {
    recentSearches = [{ query: 'When does the boiler warranty end?', created_at: '2026-12-01T10:00:00Z' }];
    answers(answer());
    renderAsk();
    await userEvent.setup().click(screen.getByRole('button', { name: /When does the boiler warranty end\?/ }));
    expect(sentBodies()[0]?.query).toBe('When does the boiler warranty end?');
  });

  it('starts a new question and can go back to the last answer without asking again', async () => {
    answers(answer());
    renderAsk();
    await ask('How much was the bill?');
    await screen.findByText(/Answered from 1 document/);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'New question' }));
    expect(screen.getByRole('heading', { level: 1, name: 'Ask your documents' })).toBeInTheDocument();
    expect(screen.getByTestId('url')).toHaveTextContent(/^$/);

    await user.click(screen.getByRole('button', { name: /How much was the bill\?.*Last answer/ }));
    expect(await screen.findByText(/Answered from 1 document/)).toBeInTheDocument();
    expect(mockStream).toHaveBeenCalledTimes(1);
  });

  it('sends the conversation on a follow-up but starts a fresh one after New question', async () => {
    answers(answer({ conversation_id: 'c-1' }), answer({ conversation_id: 'c-1' }), answer({ conversation_id: 'c-2' }));
    renderAsk();
    await ask('How much was the bill?');
    await screen.findByText(/Answered from 1 document/);
    await ask('And the car?', 'Ask a follow-up');
    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(2));
    expect(sentBodies()[1]).toMatchObject({ conversation_id: 'c-1' });
    await waitFor(() => expect(screen.getAllByText(/Answered from 1 document/)).toHaveLength(2));

    const user = userEvent.setup();
    await user.click(screen.getAllByRole('button', { name: 'New question' }).at(-1) as HTMLElement);
    await ask('When does the warranty end?');
    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(3));
    expect(sentBodies()[2]).not.toHaveProperty('conversation_id');
    expect(sentBodies()[2]).not.toHaveProperty('history');
  });

  it('starts a fresh conversation for a question asked in the moment New question is pressed', async () => {
    answers(answer({ conversation_id: 'c-1' }), answer({ conversation_id: 'c-2' }));
    renderAsk();
    await ask('How much was the bill?');
    await screen.findByText(/Answered from 1 document/);

    // Typed before the home has taken the thread's place.
    const button = screen.getByRole('button', { name: 'New question' });
    const field = screen.getByRole('textbox', { name: 'Ask a follow-up' });
    await act(async () => {
      button.click();
      fireEvent.change(field, { target: { value: 'When does the warranty end?' } });
      fireEvent.submit(field.closest('form') as HTMLFormElement);
    });
    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(2));
    expect(sentBodies()[1]).not.toHaveProperty('conversation_id');
    expect(sentBodies()[1]).not.toHaveProperty('history');
  });

  it('keeps the next question to the documents of an answer when asked', async () => {
    answers(answer());
    renderAsk();
    await ask('How much was the bill?');
    await screen.findByText(/Answered from 1 document/);
    await userEvent.setup().click(screen.getByRole('button', { name: 'Ask about this' }));
    expect(screen.getByRole('textbox', { name: 'Ask about this document' })).toHaveFocus();
  });

  it('puts the scope in the link when it is set, without asking again, and takes it out when cleared', async () => {
    answers(answer());
    renderAsk();
    await ask('How much was the bill?');
    await screen.findByText(/Answered from 1 document/);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Ask about this' }));
    await waitFor(() => expect(screen.getByTestId('url')).toHaveTextContent(/about=\d+/));
    expect(screen.getByTestId('url')).toHaveTextContent(/q=How/);
    expect(mockStream).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button', { name: 'Ask about every document again' }));
    await waitFor(() => expect(screen.getByTestId('url')).not.toHaveTextContent(/about=\d/));
    expect(mockStream).toHaveBeenCalledTimes(1);
  });

  it('shows the kept answer and the scope again on return, without asking again', async () => {
    answers(answer());
    const first = renderAsk();
    await ask('How much was the bill?');
    await screen.findByText(/Answered from 1 document/);
    await userEvent.setup().click(screen.getByRole('button', { name: 'Ask about this' }));
    const link = (await screen.findByTestId('url')).textContent ?? '';
    first.unmount();

    renderAsk(`/${link}`);
    expect(await screen.findByText(/Answered from 1 document/)).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Ask about this document' })).toBeInTheDocument();
    expect(mockStream).toHaveBeenCalledTimes(1);
  });

  it('asks every document when a question kept to some found nothing', async () => {
    answers(answer({ answer_status: 'not_found', answer: 'Not in this one.' }), answer());
    renderAsk('/?q=total&doc=7&tag=3');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Ask every document' }));
    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(2));
    expect(sentBodies()[1]?.filters).toEqual({
      tag_ids: [],
      correspondent_id: null,
      document_type_id: null,
      date_from: null,
      date_to: null,
    });
    expect(screen.getByTestId('url')).toHaveTextContent(/^\?q=total$/);
  });

  it('names the filters a question was asked under', async () => {
    answers(answer());
    renderAsk('/?q=total&tag=3&from=2024-01-01');
    expect(await screen.findByText('Filtered by Receipt · since 1 January 2024')).toBeInTheDocument();
  });
  it('names dates that alone limit a question as the dates documents carry', async () => {
    answers(answer());
    renderAsk('/?q=total&from=2026-03-01&to=2026-03-31');
    expect(await screen.findByText('Dated March 2026')).toBeInTheDocument();
  });
  it('names an open date limit as from or up to a day', async () => {
    answers(answer());
    renderAsk('/?q=total&to=2026-03-31');
    expect(await screen.findByText('Dated up to 31 March 2026')).toBeInTheDocument();
  });

  it('puts the phone keyboard away once a question is sent', async () => {
    coarsePointer();
    answers(answer());
    renderAsk();
    const field = screen.getByRole('textbox', { name: 'Ask a question' });
    await ask('How much was the bill?');
    await screen.findByText(/Answered from 1 document/);
    expect(field).not.toHaveFocus();
    expect(screen.getByRole('textbox', { name: 'Ask a follow-up' })).not.toHaveFocus();
  });

  it('keeps the filters an earlier turn was asked under once the newest asks every document', async () => {
    answers(answer(), answer({ answer_status: 'not_found', answer: 'Not there.' }), answer());
    renderAsk('/?q=total&tag=3');
    await screen.findByText(/Answered from 1 document/);
    await ask('And the due date?', 'Ask a follow-up');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Ask every document' }));
    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(3));
    expect(within(screen.getByRole('article', { name: 'total' })).getByText('Filtered by Receipt')).toBeInTheDocument();
    expect(within(screen.getByRole('article', { name: 'And the due date?' })).queryByText(/Filtered/)).toBeNull();
  });

  it('offers to ask again a question the index was too busy for, in place of the turn', async () => {
    indexStatus = { rebuilding: '2026-12-15T10:00:00Z' };
    lastReconcile = '2026-12-14T10:00:00Z';
    answers(answer(INDEX_BUILDING), answer());
    renderAsk('/?q=bill');
    expect(await screen.findByText(/being rebuilt/)).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Ask again' }));
    expect(await screen.findByText(/Answered from 1 document/)).toBeInTheDocument();
    expect(mockStream).toHaveBeenCalledTimes(2);
    expect(screen.getAllByRole('article')).toHaveLength(1);
  });

  it('asks a question the index was too busy for again by itself once the rebuild ends', async () => {
    indexStatus = { rebuilding: '2026-12-15T10:00:00Z' };
    lastReconcile = '2026-12-14T10:00:00Z';
    answers(answer(INDEX_BUILDING), answer());
    const view = renderAsk('/?q=bill');
    await screen.findByText(/being rebuilt/);
    expect(mockStream).toHaveBeenCalledTimes(1);
    indexStatus = { rebuilding: null, sync_progress: null };
    view.again();
    expect(await screen.findByText(/Answered from 1 document/)).toBeInTheDocument();
    expect(mockStream).toHaveBeenCalledTimes(2);
  });

  it('asks an older turn the index was too busy for again, as a new turn under its own filters', async () => {
    indexStatus = { rebuilding: '2026-12-15T10:00:00Z' };
    lastReconcile = '2026-12-14T10:00:00Z';
    answers(answer(INDEX_BUILDING), answer(), answer());
    renderAsk('/?q=bill&tag=3');
    await screen.findByText(/being rebuilt/);
    await ask('And the due date?', 'Ask a follow-up');
    await screen.findByText(/Answered from 1 document/);
    await userEvent.setup().click(within(screen.getByRole('article', { name: 'bill' })).getByRole('button', { name: 'Ask again' }));
    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(3));
    expect(sentBodies()[2]).toMatchObject({ query: 'bill', filters: { tag_ids: [3] } });
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(3));
  });

  it('stops promising to ask again once its one retry still finds the index not ready', async () => {
    indexStatus = { rebuilding: '2026-12-15T10:00:00Z' };
    lastReconcile = '2026-12-14T10:00:00Z';
    answers(answer(INDEX_BUILDING), answer(INDEX_BUILDING));
    const view = renderAsk('/?q=bill');
    expect(await screen.findByText(/will be asked again/)).toBeInTheDocument();
    indexStatus = { rebuilding: null, sync_progress: null };
    view.again();
    await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText(/will be asked again/)).toBeNull());
    expect(screen.getByText(/may not be searchable yet/)).toBeInTheDocument();
    expect(screen.queryByText(/being rebuilt/)).toBeNull();
    expect(screen.getByRole('button', { name: 'Ask again' })).toBeInTheDocument();
  });

  it('keeps saying a question came during the first read after that read finishes', async () => {
    indexStatus = { rebuilding: null, sync_progress: { done: 1, total: 10 } };
    answers(answer(INDEX_BUILDING));
    const view = renderAsk('/?q=bill');
    expect(await screen.findByText(/still being read for the first time/)).toBeInTheDocument();
    lastReconcile = '2026-12-16T10:00:00Z';
    indexStatus = { rebuilding: null, sync_progress: { done: 10, total: 10 } };
    view.again();
    expect(screen.getByText(/still being read for the first time/)).toBeInTheDocument();
    expect(screen.queryByText(/being rebuilt/)).toBeNull();
  });
});
