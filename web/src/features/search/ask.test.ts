import { describe, it, expect } from 'vitest';
import type { PhaseRecord } from '../../api/types';
import {
  buildAskRequest,
  conversationIdOf,
  historyOf,
  answerUnits,
  plainAnswer,
  progressSteps,
  readAnswer,
  scopeIds,
  shownSources,
  type AskTurn,
} from './ask';
import type { AskResponse, AskSource } from '../../api/ask';

const FILTERS = { tag_ids: [], correspondent_id: null, document_type_id: null, date_from: null, date_to: null };

function source(id: number, title = `Document ${id}`): AskSource {
  return { document_id: id, title, correspondent: null, document_type: null, created: null, tags: [], snippet: '', score: 1, paperless_url: '', relevance_tier: 'strong' };
}

function result(overrides: Partial<AskResponse> = {}): AskResponse {
  return {
    answer: 'An answer.',
    sources: [source(7)],
    plan: { specs: [] },
    stats: { llm_calls: 1, latency_ms: 900, refined: false },
    trace: { phases: [] },
    cost: { tokens: { prompt: 0, completion: 0, reasoning: 0, total: 0 }, usd: 0, local: false, llm_calls: 1 },
    outcome_kind: 'answered',
    ...overrides,
  } as AskResponse;
}

function turn(question: string, answer: string): AskTurn {
  return {
    question,
    documentIds: [],
    filters: { tag_ids: [], correspondent_id: null, document_type_id: null, date_from: null, date_to: null },
    result: result({ answer }),
  };
}

function record(phase: PhaseRecord['phase'], detail: Record<string, unknown> = {}): PhaseRecord {
  return { phase, label: phase, detail, tokens: null, cost: null, ms: 1 } as unknown as PhaseRecord;
}

describe('historyOf', () => {
  it('sends only the last three turns, oldest dropped', () => {
    const history = historyOf([turn('q1', 'a1'), turn('q2', 'a2'), turn('q3', 'a3'), turn('q4', 'a4')]);
    expect(history.map((h) => h.question)).toEqual(['q2', 'q3', 'q4']);
  });

  it('cuts a long answer to what the server accepts', () => {
    const [only] = historyOf([turn('q', 'x'.repeat(9000))]);
    expect(only?.answer).toHaveLength(8000);
  });

  it('leaves out a turn with no answer, which the server would refuse', () => {
    expect(historyOf([turn('q1', '   '), turn('q2', 'a2')])).toEqual([{ question: 'q2', answer: 'a2' }]);
  });
});

describe('scopeIds', () => {
  it('keeps positive whole ids once each', () => {
    expect(scopeIds([3, 3, 0, -2, 1.5, 9])).toEqual([3, 9]);
  });

  it('keeps at most fifty documents', () => {
    expect(scopeIds(Array.from({ length: 80 }, (_, i) => i + 1))).toHaveLength(50);
  });
});

describe('buildAskRequest', () => {
  it('sends neither scope nor history when there is none, as an older server expects', () => {
    const body = buildAskRequest('q', FILTERS, [], []);
    expect(body).toEqual({ query: 'q', filters: FILTERS });
  });

  it('sends the scope inside the filters and the history beside them', () => {
    const body = buildAskRequest('q', FILTERS, [4, 4, 5], [{ question: 'a', answer: 'b' }]);
    expect(body.filters).toMatchObject({ document_ids: [4, 5] });
    expect(body.history).toEqual([{ question: 'a', answer: 'b' }]);
  });

  it('sends a read limit only when one is given', () => {
    expect(buildAskRequest('q', FILTERS, [], [], 812)).toEqual({ query: 'q', filters: FILTERS, read_limit: 812 });
  });
});

describe('shownSources', () => {
  it('shows no sources for an answer the documents did not hold', () => {
    expect(shownSources(result({ answer_status: 'not_found' }))).toEqual([]);
    expect(shownSources(result({ outcome_kind: 'no_match' }))).toEqual([]);
    expect(shownSources(result({ outcome_kind: 'clarify' }))).toEqual([]);
  });

  it('shows the sources of a partial answer', () => {
    expect(shownSources(result({ answer_status: 'partial' }))).toHaveLength(1);
  });
});

describe('readAnswer', () => {
  it('draws no empty item beside real ones, in a bulleted or a numbered list', () => {
    const items = (text: string) => {
      const list = readAnswer(text, [])[0];
      return list?.kind === 'list' ? list.items.length : -1;
    };
    expect(items('- \n- first\n* \n- second')).toBe(2);
    const numbered = readAnswer('1. first\n2. \n3. third', []);
    expect(numbered.every((b) => b.kind === 'list' && b.items.every((i) => i.length > 0))).toBe(true);
    expect(numbered.map((b) => b.kind === 'list' && [b.start, b.items.length])).toEqual([
      [1, 1],
      [3, 1],
    ]);
    expect(readAnswer('- ', [])).toEqual([]);
  });

  it('ends the paragraph at an empty item but keeps a bulleted list going through one', () => {
    expect(readAnswer('para one\n- \npara two', []).map((b) => b.kind)).toEqual(['paragraph', 'paragraph']);
    expect(readAnswer('- a\n- \n- b', []).map((b) => b.kind === 'list' && b.items.length)).toEqual([2]);
  });

  const sources = [source(7), source(9)];

  it('numbers a citation by its source and hangs it on the word before it', () => {
    const units = answerUnits(readAnswer('Total due 120 EUR [doc 9].', sources));
    const eur = units?.find((u) => u.word?.text === 'EUR');
    expect(eur?.cites.map((c) => c.n)).toEqual([2]);
    expect(units?.some((u) => u.word?.text.includes('['))).toBe(false);
  });

  it('reads a marker that cites several sources at once', () => {
    const units = answerUnits(readAnswer('Both say so [doc 7, 9]', sources));
    expect(units?.at(-1)?.cites.map((c) => c.n)).toEqual([1, 2]);
  });

  it('numbers the agent\'s [doc id] citations the same way, however it groups them', () => {
    expect(plainAnswer('Paid 39.99 EUR [doc 7][doc 9].', sources)).toBe('Paid 39.99 EUR [1] [2].');
    expect(plainAnswer('Both [Doc 7, doc 9] and [doc 9,7]', sources)).toBe('Both [1] [2] and [2] [1]');
  });

  it('cites the known documents of a group and drops the unknown ones silently', () => {
    expect(plainAnswer('Both agree [doc 42, doc 9] here', sources)).toBe('Both agree [2] here');
    expect(plainAnswer('Both agree [docs 7, 42] here', sources)).toBe('Both agree [1] here');
  });

  it('never shows an agent citation of an unknown document as text', () => {
    expect(plainAnswer('See [doc 42] and [doc 42, doc 43] here', sources)).toBe('See and here');
  });

  it('leaves no space before the punctuation after a dropped citation', () => {
    expect(plainAnswer('Paid in May [doc 42]. Again [doc 42, doc 43], twice.', sources)).toBe('Paid in May. Again, twice.');
  });

  it('reads the unusual citation forms the agent may write, never printing them raw', () => {
    expect(plainAnswer('A [ doc 7 ] B [doc 7; doc 9] C [docs 9, 7] D [Doc #9] E [DOC 7 ;9]', sources)).toBe(
      'A [1] B [1] [2] C [2] [1] D [2] E [1] [2]',
    );
    expect(plainAnswer('Unknown [docs 42; 43] here', sources)).toBe('Unknown here');
  });

  it('keeps a bracketed year with no "doc" as text', () => {
    expect(plainAnswer('In [2024] and [ 2025 ] it rose', sources)).toBe('In [2024] and [ 2025 ] it rose');
  });

  it('keeps a bracketed number with no "doc" as text, as the server never counts it a source', () => {
    expect(plainAnswer('See [7] and [#9] and [7, 9] here', sources)).toBe('See [7] and [#9] and [7, 9] here');
  });

  it('keeps a bracketed year as text in a reply that shows no sources', () => {
    expect(plainAnswer('In [2024] the rate rose [doc 7]', [])).toBe('In [2024] the rate rose');
  });

  it('marks the words inside double asterisks as bold', () => {
    const units = answerUnits(readAnswer('The **total due** is', sources));
    expect(units?.filter((u) => u.word?.bold).map((u) => u.word?.text)).toEqual(['total', 'due']);
  });

  it('splits paragraphs on blank lines', () => {
    expect(readAnswer('One.\n\nTwo.', sources)).toHaveLength(2);
  });

  it('ends a line at a single newline inside a paragraph', () => {
    const blocks = readAnswer('Paid on 3 May.\nDue again in June.', sources);
    expect(blocks).toHaveLength(1);
    expect(blocks[0]?.kind === 'paragraph' && blocks[0].lines.length).toBe(2);
    expect(plainAnswer('Paid on 3 May.\nDue again in June.', sources)).toBe('Paid on 3 May.\nDue again in June.');
  });

  it('reads bulleted lines as a list, even straight after a line of text', () => {
    const blocks = readAnswer('Two letters:\n- **First:** asks for a reply [doc 7]\n* Second: a reminder', sources);
    expect(blocks.map((b) => b.kind)).toEqual(['paragraph', 'list']);
    const list = blocks[1];
    expect(list?.kind === 'list' && list.ordered).toBe(false);
    const items = list?.kind === 'list' ? list.items : [];
    expect(items).toHaveLength(2);
    expect(items[0]?.filter((u) => u.word?.bold).map((u) => u.word?.text)).toEqual(['First:']);
    expect(items[0]?.at(-1)?.cites.map((c) => c.n)).toEqual([1]);
    expect(items[1]?.[0]?.word?.text).toBe('Second:');
  });

  it('reads numbered lines as a numbered list that keeps its first number', () => {
    const [list] = readAnswer('3. Call the office\n4. Send the form', sources);
    expect(list).toMatchObject({ kind: 'list', ordered: true, start: 3 });
    expect(plainAnswer('3. Call the office\n4. Send the form', sources)).toBe('3. Call the office\n4. Send the form');
  });

  it('keeps the numbers the model wrote when an indented list sits inside a numbered one', () => {
    const text = '1. first\n   1. deep\n3. third';
    expect(plainAnswer(text, sources)).toBe('1. first\n\n1. deep\n\n3. third');
    expect(readAnswer(text, sources).map((b) => b.kind === 'list' && b.start)).toEqual([1, 1, 3]);
  });

  it('keeps a numbered list that counts on in one list', () => {
    expect(readAnswer('1. first\n   2. deep\n3. third', sources)).toHaveLength(1);
  });

  it('keeps a line that only starts with bold, a sign or a hash as text', () => {
    for (const text of ['**Total:** 5 EUR', '-5 EUR was refunded', '#123 is the reference']) {
      expect(readAnswer(text, sources).map((b) => b.kind)).toEqual(['paragraph']);
    }
  });

  it('reads a heading line as a heading', () => {
    const blocks = readAnswer('## In **short**\nIt was paid.', sources);
    expect(blocks.map((b) => b.kind)).toEqual(['heading', 'paragraph']);
    expect(blocks[0]?.kind === 'heading' && blocks[0].units.map((u) => [u.word?.text, u.word?.bold])).toEqual([
      ['In', false],
      ['short', true],
    ]);
  });

  it('reads a pipe table: header, separator, then rows padded to the widest row', () => {
    const text = 'The totals:\n| Year | Total |\n|---|--:|\n| 2029 | 40 EUR [doc 7] |\n| 2030 |\n| 2031 | 9 | extra [doc 9] |';
    const blocks = readAnswer(text, sources);
    expect(blocks.map((b) => b.kind)).toEqual(['paragraph', 'table']);
    const table = blocks[1];
    if (table?.kind !== 'table') throw new Error('no table');
    expect(table.head.map((cell) => cell.map((u) => u.word?.text).join(' '))).toEqual(['Year', 'Total', '']);
    expect(table.rows.map((row) => row.length)).toEqual([3, 3, 3]);
    expect(table.rows[0]?.[1]?.at(-1)?.cites.map((c) => c.n)).toEqual([1]);
    expect(table.rows[1]?.[1]).toEqual([]);
    expect(table.rows[2]?.[2]?.map((u) => u.word?.text)).toEqual(['extra']);
    expect(table.rows[2]?.[2]?.at(-1)?.cites.map((c) => c.n)).toEqual([2]);
  });

  it('keeps pipe lines with no separator row under them as text', () => {
    const blocks = readAnswer('| Year | Total |\n| 2029 | 40 |', sources);
    expect(blocks.map((b) => b.kind)).toEqual(['paragraph']);
    expect(answerUnits(blocks)[0]?.word?.text).toBe('|');
  });

  it('pairs bold marks across the lines of one paragraph', () => {
    const blocks = readAnswer('The **total\ndue** is 5 EUR', sources);
    expect(blocks[0]?.kind === 'paragraph' && blocks[0].lines.length).toBe(2);
    const units = answerUnits(blocks);
    expect(units.filter((u) => u.word?.bold).map((u) => u.word?.text)).toEqual(['total', 'due']);
    expect(units.some((u) => u.word?.text.includes('*'))).toBe(false);
  });

  it('never pairs bold marks across two paragraphs or two table cells', () => {
    expect(answerUnits(readAnswer('**one\n\ntwo**', sources)).some((u) => u.word?.bold)).toBe(false);
    const table = readAnswer('| A | B |\n| - | - |\n| **x | y** |', sources);
    expect(answerUnits(table).some((u) => u.word?.bold)).toBe(false);
  });

  it('never pairs bold marks across two list items', () => {
    const units = answerUnits(readAnswer('- **one\n- two**', sources));
    expect(units.some((u) => u.word?.bold)).toBe(false);
  });

  it('copies lists and tables as plain lines', () => {
    expect(plainAnswer('- **A** [doc 7]\n- B\n\n| Year | Total |\n| --- | --- |\n| 2029 | 40 |', sources)).toBe(
      '- A [1]\n- B\n\nYear | Total\n2029 | 40',
    );
  });
});

describe('progressSteps', () => {
  it('names how many documents are searched before anything is found', () => {
    expect(progressSteps([], 'retrieve', 2421).map((s) => s.label)).toEqual(['Searching 2,421 documents']);
  });

  it('counts what was found, then what was kept once the answer is being written', () => {
    const steps = progressSteps(
      [
        record('retrieve', { chunk_count: 12, doc_count: 5 }),
        record('judge', { verdicts: [{ keep: true }, { keep: false }, { keep: true }] }),
      ],
      'synthesise',
      100,
    );
    expect(steps.map((s) => [s.label, s.done])).toEqual([
      ['Found 12 passages in 5 documents', true],
      ['Read 2 documents', true],
      ['Writing the answer', false],
    ]);
  });

  it('says plainly when the search found nothing', () => {
    expect(progressSteps([record('retrieve', { chunk_count: 0, doc_count: 0 })], null, 10)[0]?.label).toBe('Found nothing that matches');
  });

  it('counts the matching documents of a set question, then how many are checked, in tens, under one key', () => {
    const matched = [record('plan'), record('match', { matched: 812, reading: 300 })];
    const checking = progressSteps(matched, 'read', 2421, { phase: 'read', done: 147, total: 300 });
    expect(checking.map((s) => [s.key, s.label, s.done])).toEqual([
      ['search', 'Found 812 matching documents', true],
      ['read', 'Checking 140 of 300 documents', false],
    ]);
    const finished = progressSteps([...matched, record('read', { read: 300 })], 'synthesise', 2421, { phase: 'read', done: 300, total: 300 });
    expect(finished.map((s) => [s.key, s.label, s.done])).toEqual([
      ['search', 'Found 812 matching documents', true],
      ['read', 'Checked 300 documents', true],
      ['write', 'Writing the answer', false],
    ]);
  });

  it('says a set question waits for another to finish, then moves on to checking under the same key', () => {
    const matched = [record('plan'), record('match', { matched: 812, reading: 300 })];
    const waiting = progressSteps(matched, 'read', 2421, { phase: 'wait', done: 0, total: 0 });
    expect(waiting.map((s) => [s.key, s.label, s.done])).toEqual([
      ['search', 'Found 812 matching documents', true],
      ['read', 'Waiting for another question to finish', false],
    ]);
    const checking = progressSteps(matched, 'read', 2421, { phase: 'read', done: 10, total: 300 });
    expect(checking[1]?.key).toBe('read');
    expect(checking[1]?.label).toBe('Checking 10 of 300 documents');
  });

  it('shows no step for a progress name it does not know', () => {
    const matched = [record('plan'), record('match', { matched: 812, reading: 300 })];
    const steps = progressSteps(matched, null, 2421, { phase: 'later' as 'wait', done: 1, total: 2 });
    expect(steps.map((s) => s.key)).toEqual(['search']);
  });

  it('shows the last few of a set being checked as they are, not rounded down', () => {
    const steps = progressSteps([record('match', { matched: 296 })], 'read', 2421, { phase: 'read', done: 296, total: 296 });
    expect(steps[1]?.label).toBe('Checking 296 of 296 documents');
  });

  it('says the newest documents are being checked for a question about the latest one', () => {
    const steps = progressSteps([record('plan', { intent: 'latest' }), record('match', { matched: 40 })], 'read', 2421, { phase: 'read', done: 8, total: 40 });
    expect(steps[1]?.label).toBe('Checking the newest documents');
  });

  it('shows the usual steps when a set question falls back to searching', () => {
    const steps = progressSteps([record('match', { matched: 0 }), record('retrieve', { chunk_count: 3, doc_count: 2 })], 'judge', 2421);
    expect(steps.map((s) => s.label)).toEqual(['Found 3 passages in 2 documents', 'Reading the closest matches']);
  });

  it('counts the found documents being noted, in tens, then how many were noted, under one key', () => {
    const found = [record('retrieve', { chunk_count: 120, doc_count: 50 })];
    const noting = progressSteps(found, 'note', 2421, { phase: 'note', done: 18, total: 50 });
    expect(noting.map((s) => [s.key, s.label, s.done])).toEqual([
      ['search', 'Found 120 passages in 50 documents', true],
      ['note', 'Noting 10 of 50 documents', false],
    ]);
    expect(progressSteps(found, 'note', 2421)[1]?.label).toBe('Noting the documents found');
    const writing = progressSteps([...found, record('note', { done: 50, total: 50, from_cache: 20 })], 'synthesise', 2421);
    expect(writing.map((s) => [s.key, s.label, s.done])).toEqual([
      ['search', 'Found 120 passages in 50 documents', true],
      ['note', 'Noted 50 documents', true],
      ['write', 'Writing the answer', false],
    ]);
  });

  it('shows ordering while the question-aware scan runs, and only when it ran', () => {
    const noted = [record('retrieve', { chunk_count: 120, doc_count: 50 }), record('note', { done: 50, total: 50 })];
    const ordering = progressSteps(noted, 'order', 2421);
    expect(ordering.map((s) => [s.key, s.label, s.done])).toContainEqual(['order', 'Ordering them by the question', false]);
    const scanned = progressSteps([...noted, record('order', { scanned: true })], 'synthesise', 2421);
    expect(scanned.map((s) => [s.key, s.label, s.done])).toContainEqual(['order', 'Ordered them by the question', true]);
    const kept = progressSteps([...noted, record('order', { scanned: false })], 'synthesise', 2421);
    expect(kept.map((s) => s.key)).toEqual(['search', 'note', 'write']);
  });

  it('shows one step for an answer found from earlier', () => {
    expect(progressSteps([record('cache')], null, 10)).toEqual([{ key: 'cache', label: 'Found this answer from earlier', done: true }]);
  });
});

describe('follow-ups continue the conversation', () => {
  it('sends the previous answer\'s conversation id, and none for a new question', () => {
    expect(buildAskRequest('q', FILTERS, [], [], undefined, 'c-1')).toMatchObject({ conversation_id: 'c-1' });
    expect(buildAskRequest('q', FILTERS, [], [])).not.toHaveProperty('conversation_id');
  });

  it('takes the id from the latest turn only', () => {
    const first = { ...turn('q1', 'a1'), result: result({ conversation_id: 'c-1' }) };
    const second = { ...turn('q2', 'a2'), result: result({ conversation_id: 'c-2' }) };
    expect(conversationIdOf([first, second])).toBe('c-2');
    expect(conversationIdOf([])).toBeUndefined();
    expect(conversationIdOf([turn('q', 'a')])).toBeUndefined();
  });
});

describe('progressSteps for the agent', () => {
  it('shows each tool step in words, then the one running', () => {
    const steps = progressSteps(
      [record('semantic_search', { query: 'electricity bill', results: 12 }), record('fetch_documents', { document_ids: [1, 2, 3], chars: 41_000 })],
      'answer',
      10,
    );
    expect(steps.map((s) => s.label)).toEqual([
      "Searched 'electricity bill' · 12 results",
      'Read 3 documents · 41k characters',
      'Writing the answer',
    ]);
    expect(steps.map((s) => s.done)).toEqual([true, true, false]);
    expect(new Set(steps.map((s) => s.key)).size).toBe(3);
  });

  it('shows a running first tool and never crashes on an unknown one', () => {
    expect(progressSteps([], 'keyword_search', 10).map((s) => s.label)).toEqual(['Looking up keywords']);
    expect(progressSteps([record('mystery')], null, 10).map((s) => s.label)).toEqual(['Looked something up']);
  });
});
