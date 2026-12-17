import { describe, it, expect, vi } from 'vitest';
import { render, screen, within, fireEvent, act, cleanup } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import type { PhaseRecord } from '../../../api/types';
import type { AskResponse, AskSource } from '../../../api/ask';
import { Turn, type TurnProps, type TurnState } from './Turn';

function source(id: number, title: string): AskSource {
  return {
    document_id: id,
    title,
    correspondent: null,
    document_type: null,
    created: null,
    tags: [],
    snippet: '',
    score: 1,
    paperless_url: '',
    relevance_tier: 'strong',
    passages: [{ text: `Passage of ${title}`, page_hint: null }],
  };
}

const LEASE = source(7, 'Lease');
const DEPOSIT = source(9, 'Deposit receipt');

function done(overrides: Partial<AskResponse> = {}): TurnState {
  return {
    status: 'done',
    result: {
      answer: 'The **deposit** is 900 EUR [doc 9] and the lease runs a year [doc 7].',
      sources: [LEASE, DEPOSIT],
      plan: { specs: [] },
      stats: { llm_calls: 1, latency_ms: 40, refined: false },
      trace: { phases: [] },
      cost: { tokens: { prompt: 0, completion: 0, reasoning: 0, total: 0 }, usd: 0, local: false, llm_calls: 1 },
      outcome_kind: 'answered',
      answer_status: 'direct',
      ...overrides,
    } as AskResponse,
  };
}

function renderTurn(props: Partial<TurnProps> = {}) {
  const handlers = {
    onOpenSource: vi.fn(),
    onRetry: vi.fn(),
    onNewQuestion: vi.fn(),
    onAskAbout: vi.fn(),
    onAskEverything: vi.fn(),
  };
  render(
    <MemoryRouter>
    <Turn
      question="What is the deposit?"
      context={null}
      state={done()}
      last
      live={false}
      documentCount={2421}
      narrowed={false}
      {...handlers}
      {...props}
    />
    </MemoryRouter>,
  );
  return handlers;
}

describe('Turn', () => {
  it('shows what the search is doing while it runs', () => {
    renderTurn({ state: { status: 'streaming', phaseRecords: [], activePhase: 'plan' } });
    expect(screen.getByText('Searching 2,421 documents')).toBeInTheDocument();
  });

  it('offers to try again after a failure', async () => {
    const { onRetry } = renderTurn({
      state: { status: 'error', error: { message: 'The server stopped.', status: 500 } },
    });
    expect(screen.getByText('The search did not finish.')).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole('button', { name: /Try again/ }));
    expect(onRetry).toHaveBeenCalled();
  });

  it('says how the answer was reached, leaving out a time too short to mean anything', () => {
    renderTurn();
    expect(screen.getByText('Answered from 2 documents')).toBeInTheDocument();
  });

  it('numbers the citations by source and opens the source cited', async () => {
    const { onOpenSource } = renderTurn();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Source 2: Deposit receipt' }));
    expect(onOpenSource).toHaveBeenCalledWith(DEPOSIT, 2);
  });

  it('lights the note of the citation in focus', () => {
    renderTurn();
    const note = within(screen.getByRole('region', { name: 'Sources' })).getByRole('button', { name: /Deposit receipt/ });
    expect(note.className).not.toMatch(/pointed/);
    fireEvent.focus(screen.getByRole('button', { name: 'Source 2: Deposit receipt' }));
    expect(note.className).toMatch(/pointed/);
  });

  it('moves focus to the first source it shows when all sources are asked for', async () => {
    const many = Array.from({ length: 7 }, (_, i) => source(100 + i, `Seed receipt ${i + 1}`));
    renderTurn({ state: done({ sources: many, answer: 'Seeds were bought [doc 100].' }) });
    await userEvent.setup().click(screen.getByRole('button', { name: 'Show all 7 sources' }));
    expect(within(screen.getByRole('region', { name: 'Sources' })).getByRole('button', { name: /Seed receipt 6/ })).toHaveFocus();
  });

  it('copies the answer as plain text with its citation numbers', async () => {
    const user = userEvent.setup();
    const writeText = vi.spyOn(navigator.clipboard, 'writeText');
    renderTurn();
    await user.click(screen.getByRole('button', { name: 'Copy' }));
    expect(writeText).toHaveBeenCalledWith('The deposit is 900 EUR [2] and the lease runs a year [1].');
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument();
  });

  it('leads with the headline figure, then the prose, then the other blocks', () => {
    renderTurn({
      state: done({
        blocks: [
          { type: 'facts', title: 'Lease terms', items: [{ label: 'Term', value: '12 months', cite: [7] }] },
          { type: 'figure', label: 'Deposit', value: '900 EUR', cite: [9], delta: null },
        ],
      }),
    });
    const figure = screen.getByText('900 EUR', { selector: 'p' });
    const prose = screen.getByText('deposit', { selector: 'strong' });
    const facts = screen.getByRole('region', { name: 'Lease terms' });
    expect(figure.compareDocumentPosition(prose) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(prose.compareDocumentPosition(facts) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('shows markup in a block as text, never as elements', () => {
    renderTurn({
      state: done({
        blocks: [
          {
            type: 'facts',
            title: 'Notes',
            items: [{ label: 'Reference', value: '<img src=x onerror=alert(1)><b>bold</b>', cite: [7] }],
          },
        ],
      }),
    });
    const notes = screen.getByRole('region', { name: 'Notes' });
    expect(within(notes).getByText('<img src=x onerror=alert(1)><b>bold</b>')).toBeInTheDocument();
    expect(notes.querySelector('img, b')).toBeNull();
  });

  it('copies only the prose of an answer that has blocks', async () => {
    const user = userEvent.setup();
    const writeText = vi.spyOn(navigator.clipboard, 'writeText');
    renderTurn({
      state: done({ blocks: [{ type: 'figure', label: 'Deposit', value: '900 EUR', cite: [9], delta: null }] }),
    });
    await user.click(screen.getByRole('button', { name: 'Copy' }));
    expect(writeText).toHaveBeenCalledWith('The deposit is 900 EUR [2] and the lease runs a year [1].');
  });

  it('says how much of the matching set a partial answer read', () => {
    renderTurn({
      state: done({ answer_status: 'partial', coverage: { matched: 36, read: 10, basis: 'filters' } }),
    });
    expect(screen.getByText('Read 10 of 36 matching documents')).toBeInTheDocument();
  });

  it('says why a partial answer is partial when the server gives a reason', () => {
    renderTurn({
      state: done({
        answer_status: 'partial',
        status_reason: ' no receipt found for the 2026 renewal ',
        coverage: { matched: 19, read: 6, basis: 'filters', noted: 13 },
      }),
    });
    expect(screen.getByText('Partly answered: no receipt found for the 2026 renewal')).toBeInTheDocument();
    cleanup();
    for (const reason of ['  ', 7]) {
      renderTurn({ state: done({ answer_status: 'partial', status_reason: reason } as unknown as Partial<AskResponse>) });
      expect(screen.getByText(/^Partly answered from 2 documents/)).toBeInTheDocument();
      cleanup();
    }
  });

  it('says nothing of how many were read when every match was read or noted', () => {
    renderTurn({
      state: done({ answer_status: 'partial', coverage: { matched: 19, read: 6, basis: 'filters', noted: 13 } }),
    });
    expect(screen.queryByText(/matching document/)).toBeNull();
  });

  it('says how many were read and noted when some match was neither', () => {
    renderTurn({
      state: done({ answer_status: 'partial', coverage: { matched: 60, read: 6, basis: 'filters', noted: 40 } }),
    });
    expect(screen.getByText('Read 6 of 60 matching documents and noted 40 more')).toBeInTheDocument();
  });

  it('says why reading stopped short, and offers to read the documents left', async () => {
    const onReadRest = vi.fn();
    renderTurn({
      onReadRest,
      state: done({
        answer_status: 'partial',
        coverage: { matched: 812, read: 210, basis: 'mixed' },
        continuation: { read_limit: 300, remaining: 602, reason: 'time' },
      }),
    });
    expect(screen.getByText('Read 210 of 812 matching documents before it took too long')).toBeInTheDocument();
    // The limit stays as it was: only the 90 not reached before the time ran out are read next.
    await userEvent.setup().click(screen.getByRole('button', { name: 'Read the next 90' }));
    expect(onReadRest).toHaveBeenCalledWith(300);
  });

  it('offers to read every other matching document, or the next 2,000 when more are left', () => {
    renderTurn({
      onReadRest: vi.fn(),
      state: done({
        answer_status: 'partial',
        coverage: { matched: 812, read: 300, basis: 'filters' },
        continuation: { read_limit: 812, remaining: 512, reason: 'limit' },
      }),
    });
    expect(screen.getByText('Read 300 of 812 matching documents')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Read the other 512' })).toBeInTheDocument();
    cleanup();
    renderTurn({
      onReadRest: vi.fn(),
      state: done({
        answer_status: 'partial',
        coverage: { matched: 9000, read: 300, basis: 'filters' },
        continuation: { read_limit: 2300, remaining: 8700, reason: 'limit' },
      }),
    });
    expect(screen.getByRole('button', { name: 'Read the next 2,000' })).toBeInTheDocument();
  });

  it('counts a set answer by the documents its figures come from, not by the sources it lists', () => {
    renderTurn({
      state: done({
        answer_status: 'partial',
        coverage: { matched: 812, read: 300, basis: 'mixed', relevant: 290, unconfirmed: 0 },
        continuation: { read_limit: 812, remaining: 512, reason: 'limit' },
      }),
    });
    expect(screen.getByText('Partly answered from 290 documents')).toBeInTheDocument();
  });

  it('says a set answer that read every match is partial only for the amounts it could not confirm', () => {
    renderTurn({
      onReadRest: vi.fn(),
      state: done({
        answer_status: 'partial',
        coverage: { matched: 496, read: 496, basis: 'mixed', relevant: 484, unconfirmed: 1 },
      }),
    });
    expect(screen.getByText('Partly answered from 484 documents; 1 amount could not be confirmed')).toBeInTheDocument();
    expect(screen.queryByText(/matching document/)).toBeNull();
    expect(screen.queryByRole('button', { name: /^Read the/ })).toBeNull();
  });

  it('says a set question turned away while others read was not read, and offers to ask again', async () => {
    const onReadRest = vi.fn();
    renderTurn({
      onReadRest,
      state: done({
        answer_status: 'partial',
        coverage: { matched: 812, read: 0, basis: 'mixed', relevant: 0, unconfirmed: 0 },
        continuation: { read_limit: 300, remaining: 812, reason: 'busy' },
      }),
    });
    expect(screen.getByText('Not answered yet')).toBeInTheDocument();
    expect(
      screen.getByText('Read none of 812 matching documents: other questions that read many documents are running. Try again in a moment.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Read the/ })).toBeNull();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Ask again' }));
    expect(onReadRest).toHaveBeenCalledWith(300);
  });

  it('says how many documents read were judged not to be what was asked about', () => {
    renderTurn({
      state: done({
        answer_status: 'direct',
        coverage: { matched: 496, read: 496, basis: 'mixed', relevant: 484, unconfirmed: 0, excluded: 12, excluded_as: 'receipts' },
      }),
    });
    expect(screen.getByText('Answered from 484 documents · 12 judged not to be receipts')).toBeInTheDocument();
    cleanup();
    renderTurn({
      state: done({
        answer_status: 'partial',
        coverage: { matched: 812, read: 300, basis: 'mixed', relevant: 299, unconfirmed: 0, excluded: 1, excluded_as: null },
        continuation: { read_limit: 812, remaining: 512, reason: 'limit' },
      }),
    });
    expect(screen.getByText('Partly answered from 299 documents · 1 judged not to count')).toBeInTheDocument();
  });

  it('says plainly when a set has more documents than one question reads', () => {
    renderTurn({
      onReadRest: vi.fn(),
      state: done({
        answer_status: 'partial',
        coverage: { matched: 2600, read: 2000, basis: 'mixed', relevant: 2000, unconfirmed: 0 },
        continuation: null,
      }),
    });
    expect(
      screen.getByText('Read 2,000 of 2,600 matching documents, the most one question reads. Ask about a shorter period to cover the rest.'),
    ).toBeInTheDocument();
  });

  it('offers no more reading on a complete answer', () => {
    renderTurn({
      onReadRest: vi.fn(),
      state: done({ answer_status: 'direct', continuation: { read_limit: 812, remaining: 512, reason: 'limit' } }),
    });
    expect(screen.queryByRole('button', { name: /^Read the/ })).toBeNull();
  });

  it('says nothing of coverage when the answer read every match, or the matches could not be counted', () => {
    renderTurn({ state: done({ answer_status: 'direct', coverage: { matched: 2, read: 2, basis: 'filters' } }) });
    expect(screen.queryByText(/matching document/)).toBeNull();
    cleanup();
    renderTurn({ state: done({ answer_status: 'partial', coverage: { matched: null, read: 4, basis: null } }) });
    expect(screen.queryByText(/matching document/)).toBeNull();
  });

  it('draws the answer without a coverage line when the coverage is malformed', () => {
    for (const coverage of [
      { matched: 36, read: '10' },
      { read: 10 },
      { matched: 36 },
    ]) {
      renderTurn({ state: done({ answer_status: 'partial', coverage } as unknown as Partial<AskResponse>) });
      expect(screen.getByText('deposit', { selector: 'strong' })).toBeInTheDocument();
      expect(screen.queryByText(/^Read /)).toBeNull();
      cleanup();
    }
  });

  it('says plainly when the answer could not be copied, and never that it was', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined });
    renderTurn();
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
    expect(await screen.findByRole('status')).toHaveTextContent(/couldn.t copy/i);
    expect(screen.queryByRole('button', { name: 'Copied' })).toBeNull();
    vi.unstubAllGlobals();
  });

  it('tells a failed copy beside the button, with no notice floating over the page, then offers Copy again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined });
    renderTurn();
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
    expect(await screen.findByRole('status')).toHaveTextContent(/couldn.t copy.*select the text/i);
    expect(screen.queryByRole('alert')).toBeNull();

    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('keeps the next question to the documents of this answer', async () => {
    const { onAskAbout } = renderTurn();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Ask about these' }));
    expect(onAskAbout).toHaveBeenCalledWith([7, 9]);
  });

  it('offers a new question only on the newest turn', () => {
    renderTurn({ last: false });
    expect(screen.queryByRole('button', { name: 'New question' })).toBeNull();
  });

  it('offers to ask every document when a limited question found nothing', async () => {
    const { onAskEverything } = renderTurn({ state: done({ answer_status: 'not_found' }), narrowed: true });
    expect(screen.getByText('Not found in your documents')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Source/ })).toBeNull();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Ask every document' }));
    expect(onAskEverything).toHaveBeenCalled();
  });

  it('explains a search that matched nothing in the terms of why', () => {
    renderTurn({
      state: done({ outcome_kind: 'no_match', no_match_reason: 'judge_rejected', candidate_count: 4, answer: '', sources: [] }),
    });
    expect(screen.getByText(/I read 4 documents that looked close/)).toBeInTheDocument();
  });

  it('says a search that ran while the index was filling is not a verdict on the documents', () => {
    renderTurn({
      state: done({ outcome_kind: 'no_match', no_match_reason: 'index_building', answer: '', sources: [] }),
    });
    expect(screen.getByText(/index is being rebuilt, so what you asked about may not be searchable yet/)).toBeInTheDocument();
    expect(screen.queryByText('Not found in your documents')).toBeNull();
    expect(screen.queryByText(/Nothing in your documents matched/)).toBeNull();
  });

  it('says the documents are still being read for the first time on a new install', () => {
    renderTurn({
      state: done({ outcome_kind: 'no_match', no_match_reason: 'index_building', answer: '', sources: [] }),
      indexWork: 'first-read',
    });
    expect(screen.getByText(/still being read for the first time/)).toBeInTheDocument();
    expect(screen.queryByText(/being rebuilt/)).toBeNull();
  });

  it('offers to ask again an older turn the index was too busy for, without promising it will be', async () => {
    const { onRetry } = renderTurn({
      state: done({ outcome_kind: 'no_match', no_match_reason: 'index_building', answer: '', sources: [] }),
      last: false,
    });
    expect(screen.queryByText(/will be asked again/)).toBeNull();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Ask again' }));
    expect(onRetry).toHaveBeenCalled();
  });

  it('promises the question will be asked again only when it will be', () => {
    const state = done({ outcome_kind: 'no_match', no_match_reason: 'index_building', answer: '', sources: [] });
    renderTurn({ state, asksAgain: true });
    expect(screen.getByText(/will be asked again when that finishes/)).toBeInTheDocument();
    cleanup();
    renderTurn({ state, asksAgain: false });
    expect(screen.queryByText(/will be asked again/)).toBeNull();
    expect(screen.getByRole('button', { name: 'Ask again' })).toBeInTheDocument();
  });

  it('does not speak of a rebuild when none was running', () => {
    renderTurn({
      state: done({ outcome_kind: 'no_match', no_match_reason: 'index_building', answer: '', sources: [] }),
      indexWork: 'update',
    });
    expect(screen.getByText(/may not be searchable yet/)).toBeInTheDocument();
    expect(screen.queryByText(/rebuilt|first time/)).toBeNull();
  });

  it('points an admin whose provider is out of credit to the AI settings, beside the retry', async () => {
    const state: TurnState = {
      status: 'error',
      error: { kind: 'provider', message: 'The AI provider refused the request: your account is out of credit.' },
    };
    render(
      <MemoryRouter>
        <Routes>
          <Route
            path="/"
            element={
              <Turn
                question="What is the deposit?"
                context={null}
                state={state}
                last
                live={false}
                documentCount={2421}
                narrowed={false}
                admin
                onOpenSource={vi.fn()}
                onRetry={vi.fn()}
                onNewQuestion={vi.fn()}
                onAskAbout={vi.fn()}
                onAskEverything={vi.fn()}
              />
            }
          />
          <Route path="/settings/ai" element={<p>AI settings page</p>} />
        </Routes>
      </MemoryRouter>,
    );
    const settings = screen.getByRole('button', { name: 'Open AI settings' });
    // One row of equal actions, not a link of its own below the retry.
    expect(settings.parentElement).toBe(screen.getByRole('button', { name: 'Try again' }).parentElement);
    await userEvent.setup().click(settings);
    expect(screen.getByText('AI settings page')).toBeInTheDocument();
  });

  it('shows a member no link to Connections when the provider is out of credit', () => {
    renderTurn({
      state: { status: 'error', error: { kind: 'provider', message: 'out of credit' } },
      admin: false,
    });
    expect(screen.queryByRole('button', { name: 'Open AI settings' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
  });

  describe.each([
    ['in the stream', { kind: 'model' }],
    ['before the stream', { status: 502 }],
  ])('a failed AI call reported %s', (_, how) => {
    const failed = (reason?: string): TurnState => ({
      status: 'error',
      error: { ...how, message: 'Error code: 400 - invalid_request_error', ...(reason !== undefined ? { reason } : {}) },
    });

    it('points an admin to the AI settings when the AI service turned the request down', async () => {
      render(
        <MemoryRouter>
          <Routes>
            <Route
              path="/"
              element={
                <Turn
                  question="What is the deposit?"
                  context={null}
                  state={failed('turned_down')}
                  last
                  live={false}
                  documentCount={2421}
                  narrowed={false}
                  admin
                  onOpenSource={vi.fn()}
                  onRetry={vi.fn()}
                  onNewQuestion={vi.fn()}
                  onAskAbout={vi.fn()}
                  onAskEverything={vi.fn()}
                />
              }
            />
            <Route path="/settings/ai" element={<p>AI settings page</p>} />
          </Routes>
        </MemoryRouter>,
      );
      expect(screen.getByRole('alert')).toHaveTextContent(/turned this request down/);
      expect(screen.queryByText(/an admin/i)).toBeNull();
      await userEvent.setup().click(screen.getByRole('button', { name: 'Open AI settings' }));
      expect(screen.getByText('AI settings page')).toBeInTheDocument();
    });

    it('tells anyone else that an admin needs to check the AI settings, with no way into them', () => {
      renderTurn({ state: failed('turned_down'), admin: false });
      expect(screen.getByRole('alert')).toHaveTextContent(/an admin needs to check the AI settings/i);
      expect(screen.queryByRole('button', { name: 'Open AI settings' })).toBeNull();
    });

    it('points a declined question to the Ask bar and keeps the thread, with no new-question button', () => {
      const { onRetry, onNewQuestion } = renderTurn({ state: failed('refused') });
      expect(screen.getByRole('alert')).toHaveTextContent(/declined/);
      expect(screen.getByRole('alert')).toHaveTextContent(/other words below/);
      expect(screen.queryByRole('button')).toBeNull();
      expect(onNewQuestion).not.toHaveBeenCalled();
      expect(onRetry).not.toHaveBeenCalled();
    });

    it('words a too-long failure so it fits a first question, and offers a new question on the last turn', async () => {
      const { onNewQuestion } = renderTurn({ state: failed('too_long') });
      expect(screen.getByRole('alert')).toHaveTextContent('This was more than the AI can read in one go.');
      expect(screen.getByRole('alert')).not.toHaveTextContent(/conversation/);
      expect(screen.queryByRole('button', { name: /Try again|Ask again/ })).toBeNull();
      await userEvent.setup().click(screen.getByRole('button', { name: 'Start a new question' }));
      expect(onNewQuestion).toHaveBeenCalled();
    });

    it('offers no new question on an earlier too-long turn, which would clear the thread', () => {
      renderTurn({ state: failed('too_long'), last: false });
      expect(screen.getByRole('alert')).toHaveTextContent(/more than the AI can read/);
      expect(screen.queryByRole('button')).toBeNull();
    });

    it.each([['busy'], [undefined], ['melted']])('keeps the plain failure and its retry for reason %s', async (reason) => {
      const { onRetry } = renderTurn({ state: failed(reason), admin: true });
      expect(screen.getByRole('alert')).toHaveTextContent('The search did not finish.');
      expect(screen.queryByRole('button', { name: 'Open AI settings' })).toBeNull();
      await userEvent.setup().click(screen.getByRole('button', { name: 'Try again' }));
      expect(onRetry).toHaveBeenCalled();
    });

    it('never puts the raw service error in front of the person', () => {
      for (const reason of ['turned_down', 'refused', 'too_long']) {
        renderTurn({ state: failed(reason) });
        expect(screen.queryByText(/400|invalid_request/)).toBeNull();
        cleanup();
      }
    });
  });

  it('says a scoped search found nothing within its limits', () => {
    renderTurn({ state: done({ outcome_kind: 'no_match', answer: '', sources: [] }), narrowed: true });
    expect(screen.getByText('Nothing matched within what this question was limited to.')).toBeInTheDocument();
  });

  it('asks for more detail when the question was too broad', () => {
    renderTurn({ state: done({ outcome_kind: 'clarify', answer: 'Too broad [doc 7].' }) });
    expect(screen.getByText('Needs a little more detail')).toBeInTheDocument();
    expect(screen.getByText(/a date, a sender or a kind of document/)).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Sources' })).toBeNull();
  });

  it('does not mark a reply that cites no document as answered', () => {
    renderTurn({ state: done({ answer: 'That is too broad to search for. Say what kind of document you mean.', sources: [] }) });
    const status = screen.getByText(/no documents cited/);
    expect(status).toHaveTextContent(/^Replied · no documents cited$/);
    expect(status.querySelector('[data-icon="check"]')).toBeNull();
  });

  it('does not say a reply cites no document while it shows its sources, whatever the count says', () => {
    renderTurn({ state: done({ coverage: { matched: 2, read: 2, basis: 'mixed', relevant: 0, unconfirmed: 0 } }) });
    expect(screen.queryByText(/no documents cited/)).toBeNull();
    expect(screen.getByText('Answered from 2 documents')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Sources' })).toBeInTheDocument();
  });

  it('does not repeat the hint when the answer already asks for a sender, a type or a date', () => {
    const answer = 'Too broad. Add a detail or two, such as the sender, the document type or a date.';
    renderTurn({ state: done({ outcome_kind: 'clarify', answer }) });
    expect(screen.getByText('Needs a little more detail')).toBeInTheDocument();
    expect(screen.queryByText(/a date, a sender or a kind of document/)).toBeNull();
  });

  it('shows the tokens, cost and caching saving under an answer, with no step list', () => {
    const judge = { phase: 'judge', label: 'Judging relevance', detail: {}, tokens: null, cost: null, ms: 3 } as unknown as PhaseRecord;
    renderTurn({
      state: done({
        trace: { phases: [judge] },
        cost: { tokens: { prompt: 40_000, completion: 5_500, reasoning: 0, total: 45_500 }, usd: 0.0653, local: false, llm_calls: 2, cache_saved_usd: 0.0323 },
      }),
    });
    expect(screen.getByText('45.5k tokens · $0.0653 · caching saved $0.0323')).toBeInTheDocument();
    expect(screen.queryByText('How this was found')).toBeNull();
    expect(screen.queryByText('Judging relevance')).toBeNull();
  });

  it('shows no usage line for an answer that made no model call', () => {
    renderTurn({ state: done({ cost: { tokens: { prompt: 0, completion: 0, reasoning: 0, total: 0 }, usd: 0, local: false, llm_calls: 0 } }) });
    expect(screen.queryByText(/tokens/)).toBeNull();
  });

  it('brings the actions of a long new answer in fully within a moment, not as the last word lands', () => {
    const long = Array.from({ length: 400 }, (_, i) => `word${i}`).join(' ');
    renderTurn({ state: done({ answer: `${long} [doc 9].` }), live: true });
    const settle = Number.parseInt(screen.getByRole('article').style.getPropertyValue('--settle'), 10);
    // The fade itself takes the standard 240 ms; both together stay within 400 ms.
    expect(settle + 240).toBeLessThanOrEqual(400);
  });

  it('holds the actions of a new answer back until its last block is in', () => {
    renderTurn({
      state: done({
        blocks: [
          { type: 'facts', title: 'Lease terms', items: [{ label: 'Term', value: '12 months', cite: [7] }] },
          { type: 'facts', title: 'Deposit', items: [{ label: 'Held by', value: 'The agent', cite: [9] }] },
        ],
      }),
      live: true,
    });
    const settle = Number.parseInt(screen.getByRole('article').style.getPropertyValue('--settle'), 10);
    const last = screen.getByRole('region', { name: 'Deposit' });
    const lastIn = Number.parseInt(last.style.getPropertyValue('--delay'), 10) + 240;
    expect(settle).toBeGreaterThanOrEqual(lastIn);
  });
});
