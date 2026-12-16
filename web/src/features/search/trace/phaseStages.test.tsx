import { describe, it, expect } from 'vitest';
import { render } from '@testing-library/react';
import {
  compactTokens,
  formatCostLabel,
  formatModelLabel,
  formatSavedUsd,
  formatSummaryCostLabel,
  formatUsd,
  ordinal,
  phaseDetailNode,
  phaseSummary,
  phaseToStages,
  verdictsOf,
} from './phaseStages';
import type { CostSummary, PhaseRecord } from '../../../api/types';

describe('compactTokens', () => {
  it('shows an exact count below 1000', () => {
    expect(compactTokens(0)).toBe('0');
    expect(compactTokens(980)).toBe('980');
  });

  it('shows one decimal below 100k, so a total and its phases read alike', () => {
    expect(compactTokens(1240)).toBe('1.2k');
    expect(compactTokens(1000)).toBe('1k');
    expect(compactTokens(21600)).toBe('21.6k');
    expect(compactTokens(12000)).toBe('12k');
    expect(compactTokens(99940)).toBe('99.9k');
  });

  it('rounds to whole thousands at and above 100k', () => {
    expect(compactTokens(99960)).toBe('100k');
    expect(compactTokens(123400)).toBe('123k');
  });
});

describe('formatUsd', () => {
  it('shows $0 for an exact zero', () => {
    expect(formatUsd(0)).toBe('$0');
  });

  it('trims trailing zeros on a sub-dollar cost', () => {
    expect(formatUsd(0.004)).toBe('$0.004');
    expect(formatUsd(0.25)).toBe('$0.25');
  });

  it('keeps two decimals at or above a dollar', () => {
    expect(formatUsd(1)).toBe('$1.00');
    expect(formatUsd(3.5)).toBe('$3.50');
  });

  it('floors a positive cost that rounds below the display precision', () => {
    expect(formatUsd(0.00001)).toBe('<$0.0001');
  });
});

describe('formatCostLabel', () => {
  it('returns undefined for a non-LLM phase (no tokens)', () => {
    expect(formatCostLabel(null, null)).toBeUndefined();
  });

  it('combines tokens and a priced cost', () => {
    expect(
      formatCostLabel(
        { prompt: 1200, completion: 40, reasoning: 0, total: 1240 },
        { usd: 0.004, local: false },
      ),
    ).toBe('1.2k tokens · $0.004');
  });

  it('shows $0 for a local provider', () => {
    expect(
      formatCostLabel(
        { prompt: 10, completion: 20, reasoning: 0, total: 30 },
        { usd: 0, local: true },
      ),
    ).toBe('30 tokens · $0');
  });

  it('shows — for an unpriced (null usd) cost', () => {
    expect(
      formatCostLabel(
        { prompt: 10, completion: 20, reasoning: 0, total: 30 },
        { usd: null, local: false },
      ),
    ).toBe('30 tokens · —');
  });

  it('shows — when the phase has tokens but a null cost', () => {
    expect(
      formatCostLabel(
        { prompt: 10, completion: 20, reasoning: 0, total: 30 },
        null,
      ),
    ).toBe('30 tokens · —');
  });
});

describe('ordinal', () => {
  it('produces st/nd/rd/th for the first four', () => {
    expect(ordinal(1)).toBe('1st');
    expect(ordinal(2)).toBe('2nd');
    expect(ordinal(3)).toBe('3rd');
    expect(ordinal(4)).toBe('4th');
  });

  it('uses "th" for the teens (11, 12, 13)', () => {
    expect(ordinal(11)).toBe('11th');
    expect(ordinal(12)).toBe('12th');
    expect(ordinal(13)).toBe('13th');
  });

  it('resumes st/nd/rd pattern after the teens', () => {
    expect(ordinal(21)).toBe('21st');
    expect(ordinal(22)).toBe('22nd');
    expect(ordinal(23)).toBe('23rd');
    expect(ordinal(101)).toBe('101st');
    expect(ordinal(111)).toBe('111th');
    expect(ordinal(112)).toBe('112th');
  });
});

describe('verdictsOf', () => {
  it('returns undefined for a non-judge phase', () => {
    const record: PhaseRecord = {
      phase: 'retrieve',
      label: 'Retrieving',
      detail: {},
      tokens: null,
      cost: null,
      ms: 1,
    };
    expect(verdictsOf(record)).toBeUndefined();
  });

  it('maps wire verdicts (doc_id) to stage verdicts (docId)', () => {
    const record: PhaseRecord = {
      phase: 'judge',
      label: 'Judging',
      detail: {
        verdicts: [
          {
            doc_id: 9823,
            title: 'A',
            keep: true,
            reason: 'yes',
            score: 0.8,
            paperless_url: 'http://paperless/documents/9823/',
          },
          { doc_id: 4410, title: null, keep: false, reason: 'no' },
        ],
      },
      tokens: null,
      cost: null,
      ms: 1,
    };
    expect(verdictsOf(record)).toEqual([
      {
        docId: 9823,
        title: 'A',
        keep: true,
        reason: 'yes',
        score: 0.8,
      },
      // A missing score maps to null.
      {
        docId: 4410,
        title: null,
        keep: false,
        reason: 'no',
        score: null,
      },
    ]);
  });

  it('tolerates a malformed verdicts value', () => {
    const record: PhaseRecord = {
      phase: 'judge',
      label: 'Judging',
      detail: { verdicts: 'not-an-array' },
      tokens: null,
      cost: null,
      ms: 1,
    };
    expect(verdictsOf(record)).toBeUndefined();
  });
});

/** Render a phase's detail node and return its text content for assertions. */
function detailText(record: PhaseRecord): string {
  const { container } = render(<>{phaseDetailNode(record)}</>);
  return container.textContent ?? '';
}

describe('phaseDetailNode — planner specs', () => {
  it('renders per-query blocks with ordinal labels, mode, filter chips, query, rationale', () => {
    const record: PhaseRecord = {
      phase: 'plan',
      label: 'Planning the query',
      detail: {
        skipped_trivial: false,
        specs: [
          {
            mode: 'keyword',
            query: 'npower energy 2024',
            filters: {
              correspondent: 'Npower',
              document_type: 'Invoice',
              tags: ['bills'],
              date_from: '2024-01-01',
              date_to: '2024-12-31',
            },
            rationale: 'find the annual spend',
          },
          {
            mode: 'semantic',
            query: 'energy bills overview',
            filters: {},
            rationale: null,
          },
        ],
      },
      tokens: null,
      cost: null,
      ms: 1,
    };
    const text = detailText(record);
    expect(text).toContain('1st query');
    expect(text).toContain('2nd query');
    expect(text).toContain('Keyword');
    expect(text).toContain('Semantic');
    expect(text).toContain('from Npower');
    expect(text).toContain('type Invoice');
    expect(text).toContain('tags bills');
    expect(text).toContain('2024-01-01→2024-12-31');
    expect(text).toContain('npower energy 2024');
    expect(text).toContain('energy bills overview');
    expect(text).toContain('find the annual spend');
  });

  it('falls back to the legacy rewritten_query when no specs are present', () => {
    const record: PhaseRecord = {
      phase: 'plan',
      label: 'Planning the query',
      detail: { rewritten_query: 'old shape', skipped_trivial: false },
      tokens: null,
      cost: null,
      ms: 1,
    };
    expect(detailText(record)).toContain('old shape');
  });

  it('reports a skipped trivial plan', () => {
    const record: PhaseRecord = {
      phase: 'plan',
      label: 'Planning the query',
      detail: { skipped_trivial: true, specs: [] },
      tokens: null,
      cost: null,
      ms: 1,
    };
    expect(detailText(record)).toContain('Trivial query');
  });
});

describe('phaseDetailNode — resolve', () => {
  it('renders resolved ids/dates and the dropped guesses', () => {
    const record: PhaseRecord = {
      phase: 'resolve',
      label: 'Resolving filters',
      detail: {
        resolved: [
          {
            spec_index: 0,
            correspondent_id: 7,
            document_type_id: null,
            tag_ids: [3, 9],
            date_from: '2024-01-01',
            date_to: null,
          },
        ],
        dropped: [{ spec_index: 0, names: ['Acme Ltd', 'Receipt'] }],
      },
      tokens: null,
      cost: null,
      ms: 1,
    };
    const text = detailText(record);
    expect(text).toContain('correspondent #7');
    expect(text).toContain('tags #3, #9');
    expect(text).toContain('from 2024-01-01');
    expect(text).toContain('Dropped (no match): Acme Ltd, Receipt');
  });

  it('renders "no filters" for a spec that resolved nothing', () => {
    const record: PhaseRecord = {
      phase: 'resolve',
      label: 'Resolving filters',
      detail: {
        resolved: [
          {
            spec_index: 0,
            correspondent_id: null,
            document_type_id: null,
            tag_ids: [],
            date_from: null,
            date_to: null,
          },
        ],
        dropped: [],
      },
      tokens: null,
      cost: null,
      ms: 1,
    };
    expect(detailText(record)).toContain('no filters');
  });
});

describe('phaseDetailNode — refine', () => {
  it('renders the gap, action, new searches as styled blocks, and carried-over', () => {
    const record: PhaseRecord = {
      phase: 'refine',
      label: 'Refining',
      detail: {
        gap: 'no figure for Q4',
        action: 're-planned: 1 new searches',
        new_specs: [
          { mode: 'semantic', query: 'Q4 invoice total', rationale: 'find the total' },
        ],
        carried_over: 3,
        noop: false,
      },
      tokens: null,
      cost: null,
      ms: 1,
    };
    const text = detailText(record);
    expect(text).toContain('Gap');
    expect(text).toContain('no figure for Q4');
    expect(text).toContain('Action');
    expect(text).toContain('re-planned: 1 new searches');
    // Rendered as a query block, not a "New search 1:" line.
    expect(text).toContain('1st query');
    expect(text).toContain('Semantic');
    expect(text).toContain('Q4 invoice total');
    expect(text).toContain('find the total');
    expect(text).not.toContain('New search 1');
    expect(text).toContain('Carried over 3 documents');
  });

  it('renders resolved filter ids as chips on a new search', () => {
    const record: PhaseRecord = {
      phase: 'refine',
      label: 'Refining',
      detail: {
        gap: 'g',
        action: 'a',
        new_specs: [
          {
            mode: 'keyword',
            query: 'payslip',
            filters: {
              correspondent_id: 7,
              document_type_id: null,
              tag_ids: [3],
              date_from: null,
              date_to: null,
            },
          },
        ],
        carried_over: 0,
        noop: false,
      },
      tokens: null,
      cost: null,
      ms: 1,
    };
    const text = detailText(record);
    expect(text).toContain('from');
    expect(text).toContain('#7');
    expect(text).toContain('tags');
    expect(text).toContain('#3');
  });

  it('omits new searches on a no-op pass', () => {
    const record: PhaseRecord = {
      phase: 'refine',
      label: 'Refining',
      detail: {
        gap: 'nothing more to add',
        action: 'no new searches → finalising on current evidence',
        new_specs: [],
        carried_over: 1,
        noop: true,
      },
      tokens: null,
      cost: null,
      ms: 1,
    };
    const text = detailText(record);
    expect(text).toContain('finalising on current evidence');
    expect(text).not.toContain('1st query');
    expect(text).toContain('Carried over 1 document');
  });
});

describe('phaseDetailNode — replan', () => {
  it('renders the gap hint and the re-planned searches as styled blocks', () => {
    const record: PhaseRecord = {
      phase: 'replan',
      label: 'Re-planning',
      detail: {
        hint: 'need the 2023 figure too',
        specs: [
          { mode: 'keyword', query: '2023 energy spend', rationale: 'narrow to 2023' },
        ],
        clarify: false,
      },
      tokens: { prompt: 50, completion: 5, reasoning: 0, total: 55 },
      cost: { usd: 0.0005, local: false },
      ms: 1,
    };
    const text = detailText(record);
    expect(text).toContain('Gap');
    expect(text).toContain('need the 2023 figure too');
    expect(text).toContain('1st query');
    expect(text).toContain('Keyword');
    expect(text).toContain('2023 energy spend');
    expect(text).toContain('narrow to 2023');
  });

  it('notes when a re-plan asked to clarify', () => {
    const record: PhaseRecord = {
      phase: 'replan',
      label: 'Re-planning',
      detail: { clarify: true },
      tokens: null,
      cost: null,
      ms: 1,
    };
    expect(detailText(record)).toContain('asked to clarify');
  });
});

describe('phaseToStages', () => {
  const planRecord: PhaseRecord = {
    phase: 'plan',
    label: 'Planning the query',
    detail: { rewritten_query: 'npower 2024', skipped_trivial: false },
    tokens: { prompt: 100, completion: 10, reasoning: 0, total: 110 },
    cost: { usd: 0.001, local: false },
    ms: 12,
  };

  it('maps completed records to done stages with cost chips', () => {
    const stages = phaseToStages([planRecord], null);
    expect(stages).toHaveLength(1);
    expect(stages[0]?.costLabel).toBe('110 tokens · $0.001');
    expect(stages[0]?.detailNode).toBeTruthy();
  });

  it('appends an active row for the in-flight phase', () => {
    const stages = phaseToStages([planRecord], 'retrieve');
    expect(stages).toHaveLength(2);
    expect(stages[1]?.label).toBe('Retrieving documents');
  });

  it('adds no in-flight row when activePhase is null', () => {
    expect(phaseToStages([planRecord], null)).toHaveLength(1);
  });
});

function makePlanRecord(numSpecs: number): PhaseRecord {
  return {
    phase: 'plan',
    label: 'Planning the query',
    detail: {
      skipped_trivial: false,
      specs: Array.from({ length: numSpecs }, (_, i) => ({
        mode: i === 0 ? 'keyword' : 'semantic',
        query: `query ${i + 1}`,
        filters: {},
        rationale: null,
      })),
    },
    tokens: null,
    cost: null,
    ms: 1,
  };
}

function makeResolveRecord(options: {
  resolved?: Record<string, unknown>[];
  dropped?: Record<string, unknown>[];
} = {}): PhaseRecord {
  return {
    phase: 'resolve',
    label: 'Resolving filters',
    detail: {
      resolved: options.resolved ?? [],
      dropped: options.dropped ?? [],
    },
    tokens: null,
    cost: null,
    ms: 1,
  };
}

function makeRetrieveRecord(chunks: Record<string, unknown>[]): PhaseRecord {
  return {
    phase: 'retrieve',
    label: 'Retrieving documents',
    detail: {
      chunk_count: chunks.length,
      doc_count: 2,
      chunks,
    },
    tokens: null,
    cost: null,
    ms: 1,
  };
}

function makeGateRecord(documents: Record<string, unknown>[]): PhaseRecord {
  return {
    phase: 'gate',
    label: 'Relevance gate',
    detail: {
      evaluated: documents.length,
      best_similarity: documents.length > 0 ? (documents[0] as Record<string, unknown>)['best_similarity'] : null,
      documents,
    },
    tokens: null,
    cost: null,
    ms: 1,
  };
}

describe('phaseSummary', () => {
  it('match and read: say how many documents matched, were checked and matched on reading', () => {
    const at = (phase: PhaseRecord['phase'], detail: Record<string, unknown>): string | null =>
      render(<>{phaseSummary({ phase, label: phase, detail, tokens: null, cost: null, ms: 1 })}</>).container.textContent;
    expect(at('match', { matched: 1812, reading: 300 })).toBe('1,812 matching documents');
    expect(at('read', { read: 300, matching: 104, failed: 0 })).toBe('300 checked, 104 match');
    expect(at('read', { read: 280, matching: 90, failed: 16 })).toBe('280 checked, 90 match · 16 could not be read');
  });

  it('note and order: say how many candidates were noted, how many from earlier, and how they were ordered', () => {
    const at = (phase: PhaseRecord['phase'], detail: Record<string, unknown>): string | null =>
      render(<>{phaseSummary({ phase, label: phase, detail, tokens: null, cost: null, ms: 1 })}</>).container.textContent;
    expect(at('note', { done: 50, total: 50, from_cache: 32 })).toBe('50 documents noted · 32 from earlier');
    expect(at('note', { done: 1, total: 1, from_cache: 0 })).toBe('1 document noted');
    expect(at('note', { done: 48, total: 50, from_cache: 0 })).toBe('48 of 50 documents noted');
    expect(at('order', { scanned: true })).toBe('Ordered by how well each fits the question');
    expect(at('order', { scanned: false })).toBe('Kept in search order');
  });

  it('plan: shows N searches planned', () => {
    const record = makePlanRecord(3);
    const { container } = render(<>{phaseSummary(record)}</>);
    expect(container.textContent).toContain('3 searches planned');
    expect(container.textContent).toContain('1 keyword');
    expect(container.textContent).toContain('2 semantic');
  });

  it('plan: skipped_trivial returns the single summary string', () => {
    const record: PhaseRecord = {
      phase: 'plan',
      label: 'Planning the query',
      detail: { skipped_trivial: true, specs: [] },
      tokens: null, cost: null, ms: 1,
    };
    const { container } = render(<>{phaseSummary(record)}</>);
    expect(container.textContent).toMatch(/trivial/i);
  });

  it('resolve: shows N kept and M dropped', () => {
    const record = makeResolveRecord({
      resolved: [
        { spec_index: 0, correspondent: { id: 7, name: 'Npower', method: 'exact' }, document_type: null, tags: [], date_from: null, date_to: null },
        { spec_index: 1, correspondent: null, document_type: null, tags: [], date_from: null, date_to: null },
      ],
      dropped: [
        { spec_index: 0, field: 'correspondent', name: 'Acme', reason: 'none', candidates: [] },
      ],
    });
    const { container } = render(<>{phaseSummary(record)}</>);
    expect(container.textContent).toContain('1 kept');
    expect(container.textContent).toContain('1 dropped');
  });

  it('retrieve: shows chunk and doc counts', () => {
    const record = makeRetrieveRecord([
      { chunk_id: 1, document_id: 1, title: 'Doc A', snippet: 'abc', vector_similarity: 0.9 },
    ]);
    const { container } = render(<>{phaseSummary(record)}</>);
    expect(container.textContent).toContain('1 chunk');
    expect(container.textContent).toContain('2 document');
  });

  it('gate: shows passed documents and best similarity', () => {
    const record = makeGateRecord([
      { document_id: 1, title: 'Doc A', best_similarity: 0.64 },
    ]);
    const { container } = render(<>{phaseSummary(record)}</>);
    expect(container.textContent).toContain('Passed 1 document');
    expect(container.textContent).toContain('0.64');
  });

  it('judge: shows all-dropped summary when bailed', () => {
    const record: PhaseRecord = {
      phase: 'judge',
      label: 'Judging relevance',
      detail: { bailed: true, degraded: false, verdicts: [] },
      tokens: null, cost: null, ms: 1,
    };
    const { container } = render(<>{phaseSummary(record)}</>);
    expect(container.textContent).toContain('No document judged relevant');
  });

  it('judge: shows kept/dropped counts', () => {
    const record: PhaseRecord = {
      phase: 'judge',
      label: 'Judging relevance',
      detail: {
        bailed: false,
        degraded: false,
        verdicts: [
          { doc_id: 1, title: 'A', keep: true, reason: 'yes', score: 0.8, paperless_url: null },
          { doc_id: 2, title: 'B', keep: false, reason: 'no', score: 0.1, paperless_url: null },
        ],
      },
      tokens: null, cost: null, ms: 1,
    };
    const { container } = render(<>{phaseSummary(record)}</>);
    expect(container.textContent).toContain('Kept 1');
    expect(container.textContent).toContain('dropped 1');
  });

  it('replan: shows a short count summary, not the full hint dump', () => {
    const record: PhaseRecord = {
      phase: 'replan',
      label: 'Re-planning',
      detail: {
        hint: 'a long winded hint about what is missing from the evidence base',
        specs: [
          { mode: 'keyword', query: 'a' },
          { mode: 'semantic', query: 'b' },
        ],
        clarify: false,
      },
      tokens: null, cost: null, ms: 1,
    };
    const { container } = render(<>{phaseSummary(record)}</>);
    expect(container.textContent).toContain('2 searches re-planned');
    expect(container.textContent).toContain('1 keyword');
    expect(container.textContent).toContain('1 semantic');
    // The summary omits the hint and per-query lines.
    expect(container.textContent).not.toContain('long winded hint');
  });

  it('replan: clarify outcome shows a short note', () => {
    const record: PhaseRecord = {
      phase: 'replan',
      label: 'Re-planning',
      detail: { clarify: true },
      tokens: null, cost: null, ms: 1,
    };
    const { container } = render(<>{phaseSummary(record)}</>);
    expect(container.textContent).toMatch(/clarify/i);
  });

  it('refine: shows new-search count and carried-over, not the full dump', () => {
    const record: PhaseRecord = {
      phase: 'refine',
      label: 'Refining',
      detail: {
        gap: 'a detailed gap description that should stay out of the summary',
        action: 're-planned: 1 new searches',
        new_specs: [{ mode: 'semantic', query: 'x' }],
        carried_over: 3,
        noop: false,
      },
      tokens: null, cost: null, ms: 1,
    };
    const { container } = render(<>{phaseSummary(record)}</>);
    expect(container.textContent).toContain('1 search added');
    expect(container.textContent).toContain('3 documents carried over');
    expect(container.textContent).not.toContain('detailed gap description');
  });

  it('refine: no-op pass shows a short finalising note', () => {
    const record: PhaseRecord = {
      phase: 'refine',
      label: 'Refining',
      detail: {
        gap: 'g', action: 'a', new_specs: [], carried_over: 1, noop: true,
      },
      tokens: null, cost: null, ms: 1,
    };
    const { container } = render(<>{phaseSummary(record)}</>);
    expect(container.textContent).toContain('No new searches');
  });
});

describe('phaseToStages summary/body split', () => {
  it('plan: stage has summary and body', () => {
    const stage = phaseToStages([makePlanRecord(2)], null)[0]!;
    const { container: sc } = render(<>{stage.summary}</>);
    expect(sc.textContent).toContain('2 searches planned');
    expect(stage.body).toBeTruthy();
  });

  it('plan: body contains ordinal labels, mode badges, query text, and rationale', () => {
    const record: PhaseRecord = {
      phase: 'plan',
      label: 'Planning the query',
      detail: {
        specs: [
          {
            mode: 'keyword',
            query: 'deed Spain',
            filters: { document_type: 'Deed' },
            rationale: 'exact terms for deed papers',
          },
          {
            mode: 'semantic',
            query: 'house ownership document',
            filters: {},
            rationale: null,
          },
        ],
      },
      tokens: null,
      cost: null,
      ms: 1,
    };
    const stage = phaseToStages([record], null)[0]!;
    const { container } = render(<>{stage.body}</>);
    const text = container.textContent ?? '';
    expect(text).toContain('1st query');
    expect(text).toContain('2nd query');
    expect(text).toContain('Keyword');
    expect(text).toContain('Semantic');
    expect(text).toContain('type');
    expect(text).toContain('Deed');
    expect(text).toContain('deed Spain');
    expect(text).toContain('house ownership document');
    expect(text).toContain('exact terms for deed papers');
  });

  it('replan: stage has a short summary and a separate styled body', () => {
    const record: PhaseRecord = {
      phase: 'replan',
      label: 'Re-planning',
      detail: {
        hint: 'missing the 2024 total',
        specs: [{ mode: 'keyword', query: '2024 total', rationale: 'why' }],
        clarify: false,
      },
      tokens: null, cost: null, ms: 1,
    };
    const stage = phaseToStages([record], null)[0]!;
    const { container: sc } = render(<>{stage.summary}</>);
    expect(sc.textContent).toContain('1 search re-planned');
    expect(stage.body).toBeTruthy();
    const { container: bc } = render(<>{stage.body}</>);
    expect(bc.textContent).toContain('1st query');
    expect(bc.textContent).toContain('2024 total');
  });

  it('refine: stage has a short summary and a separate styled body', () => {
    const record: PhaseRecord = {
      phase: 'refine',
      label: 'Refining',
      detail: {
        gap: 'g', action: 're-planned: 1 new searches',
        new_specs: [{ mode: 'semantic', query: 'follow up', rationale: 'why' }],
        carried_over: 2, noop: false,
      },
      tokens: null, cost: null, ms: 1,
    };
    const stage = phaseToStages([record], null)[0]!;
    const { container: sc } = render(<>{stage.summary}</>);
    expect(sc.textContent).toContain('1 search added');
    expect(stage.body).toBeTruthy();
    const { container: bc } = render(<>{stage.body}</>);
    expect(bc.textContent).toContain('1st query');
    expect(bc.textContent).toContain('follow up');
  });

  it('resolve: body shows ordinal label and "No filters proposed" for specs with no filters', () => {
    const record = makeResolveRecord({
      resolved: [
        { spec_index: 0, correspondent: null, document_type: null, tags: [], date_from: null, date_to: null },
      ],
      dropped: [],
    });
    const stage = phaseToStages([record], null)[0]!;
    const { container } = render(<>{stage.body}</>);
    expect(container.textContent).toContain('1st query');
    expect(container.textContent).toContain('No filters proposed');
  });

  it('resolve: body shows ordinal label, resolved name, and loosened annotation when method=loose', () => {
    const planRecord: PhaseRecord = {
      phase: 'plan',
      label: 'Planning the query',
      detail: {
        specs: [
          { mode: 'keyword', query: 'deed', filters: { document_type: 'Deed' }, rationale: null },
        ],
      },
      tokens: null,
      cost: null,
      ms: 1,
    };
    const resolveRecord = makeResolveRecord({
      resolved: [
        {
          spec_index: 0,
          correspondent: null,
          document_type: { id: 12, name: 'Property Deed', method: 'loose' },
          tags: [],
          date_from: null,
          date_to: null,
        },
      ],
      dropped: [],
    });
    const stages = phaseToStages([planRecord, resolveRecord], null);
    const resolveStage = stages[1]!;
    const { container } = render(<>{resolveStage.body}</>);
    expect(container.textContent).toContain('1st query');
    expect(container.textContent).toContain('Property Deed');
    expect(container.textContent).toContain('loosened');
    expect(container.textContent).toContain('Deed');
  });

  it('resolve: body shows reason-aware drop annotations under their query', () => {
    const record = makeResolveRecord({
      resolved: [
        { spec_index: 0, correspondent: null, document_type: null, tags: [], date_from: null, date_to: null },
      ],
      dropped: [
        { spec_index: 0, field: 'correspondent', name: 'Acme', reason: 'none', candidates: [] },
        { spec_index: 0, field: 'document_type', name: 'Deed', reason: 'near_miss', candidates: ['Property Deed', 'Trust Deed'] },
        { spec_index: 0, field: 'tags', name: 'Contract Employment', reason: 'ambiguous', candidates: ['Employment Contract', 'Contract of Employment'] },
      ],
    });
    const stage = phaseToStages([record], null)[0]!;
    const { container } = render(<>{stage.body}</>);
    const text = container.textContent ?? '';
    expect(text).toContain('Acme');
    expect(text).toContain('no matching correspondent');
    expect(text).toContain('Deed');
    expect(text).toContain('no match — nearest Property Deed, Trust Deed');
    expect(text).toContain('ambiguous — matched Employment Contract, Contract of Employment');
    // Drops sit under their query, not on a flat "Dropped (no match)" line.
    expect(text).not.toContain('Dropped (no match)');
  });

  it('resolve: a dropped guess renders under the query that proposed it, not a flat trailing line', () => {
    // The unresolved Spain tag from the 1st query must appear under that query,
    // beside its kept (loosened) type filter.
    const planRecord: PhaseRecord = {
      phase: 'plan',
      label: 'Planning the query',
      detail: {
        specs: [
          { mode: 'keyword', query: 'deed Spain', filters: { document_type: 'Deed', tags: ['Spain'] }, rationale: null },
          { mode: 'semantic', query: 'house papers', filters: {}, rationale: null },
        ],
      },
      tokens: null, cost: null, ms: 1,
    };
    const resolveRecord = makeResolveRecord({
      resolved: [
        { spec_index: 0, correspondent: null, document_type: { id: 12, name: 'Property Deed', method: 'loose' }, tags: [], date_from: null, date_to: null },
        { spec_index: 1, correspondent: null, document_type: null, tags: [], date_from: null, date_to: null },
      ],
      dropped: [
        { spec_index: 0, field: 'tags', name: 'Spain', reason: 'none', candidates: [] },
      ],
    });
    const stage = phaseToStages([planRecord, resolveRecord], null)[1]!;
    const { container } = render(<>{stage.body}</>);
    const text = container.textContent ?? '';

    expect(text).toContain('1st query');
    expect(text).toContain('Property Deed');
    expect(text).toContain('loosened from "Deed"');
    expect(text).toContain('Spain');
    expect(text).toContain('no matching tag');
    // A query that proposed nothing is still shown.
    expect(text).toContain('2nd query');
    expect(text).toContain('No filters proposed');

    // Grouped under query 1, not appended after the last block.
    expect(text.indexOf('Spain')).toBeLessThan(text.indexOf('2nd query'));
  });

  it('retrieve: body lists chunks with title and snippet', () => {
    const record = makeRetrieveRecord([
      { chunk_id: 1, document_id: 1, title: 'Land Registry Deed', snippet: 'some snippet text', vector_similarity: 0.74 },
    ]);
    const stage = phaseToStages([record], null)[0]!;
    const { container } = render(<>{stage.body}</>);
    expect(container.textContent).toContain('Land Registry Deed');
    expect(container.textContent).toContain('some snippet text');
    expect(container.textContent).toContain('0.74');
  });

  it('retrieve: the snippet carries the full text, not only the truncated one', () => {
    const record = makeRetrieveRecord([
      {
        chunk_id: 1,
        document_id: 1,
        title: 'Deed',
        snippet: 'truncated preview…',
        text: 'the full untruncated chunk passage that hovering must reveal',
        vector_similarity: 0.7,
      },
    ]);
    const stage = phaseToStages([record], null)[0]!;
    const { container } = render(<>{stage.body}</>);
    const snip = container.querySelector('[title]');
    expect(snip?.getAttribute('title')).toBe(
      'the full untruncated chunk passage that hovering must reveal',
    );
    expect(snip?.textContent).toBe('truncated preview…');
  });

  it('retrieve: the full passage falls back to the snippet when an old payload omits text', () => {
    const record = makeRetrieveRecord([
      { chunk_id: 1, document_id: 1, title: 'Deed', snippet: 'only a snippet', vector_similarity: 0.7 },
    ]);
    const stage = phaseToStages([record], null)[0]!;
    const { container } = render(<>{stage.body}</>);
    expect(container.querySelector('[title]')?.getAttribute('title')).toBe(
      'only a snippet',
    );
  });

  it('gate: body lists documents with title and similarity bar', () => {
    const record = makeGateRecord([
      { document_id: 1, title: 'Property Deed Folio', best_similarity: 0.64 },
    ]);
    const stage = phaseToStages([record], null)[0]!;
    const { container } = render(<>{stage.body}</>);
    expect(container.textContent).toContain('Property Deed Folio');
    expect(container.textContent).toContain('0.64');
  });

  it('judge: body contains verdict list from verdictsOf', () => {
    const record: PhaseRecord = {
      phase: 'judge',
      label: 'Judging relevance',
      detail: {
        bailed: false,
        degraded: false,
        verdicts: [
          { doc_id: 1, title: 'Alpha Doc', keep: true, reason: 'relevant', score: 0.9, paperless_url: null },
        ],
      },
      tokens: null, cost: null, ms: 1,
    };
    const stage = phaseToStages([record], null)[0]!;
    // The trace panel renders the verdict list from `verdicts`, so no body.
    expect(stage.body == null).toBe(true);
    expect(stage.verdicts).toBeDefined();
    expect(stage.verdicts!.length).toBe(1);
  });
});

describe('cache and model in the trace', () => {
  const tokens = { prompt: 4300, completion: 300, reasoning: 0, total: 4600 };

  it('shows tokens served from the cache before the cost', () => {
    expect(formatCostLabel({ ...tokens, cached: 3100 }, { usd: 0.012, local: false })).toBe(
      '4.6k tokens · 3.1k from cache · $0.012',
    );
  });

  it('omits the cache part when nothing was cached', () => {
    const cost = { usd: 0.012, local: false };
    expect(formatCostLabel({ ...tokens, cached: 0 }, cost)).toBe('4.6k tokens · $0.012');
    expect(formatCostLabel(tokens, cost)).toBe('4.6k tokens · $0.012');
  });

  it('shows what caching saved only when it is above zero', () => {
    const base: CostSummary = {
      tokens: { prompt: 20100, completion: 1500, reasoning: 0, total: 21600 },
      usd: 0.072,
      local: false,
      llm_calls: 3,
    };
    expect(formatSummaryCostLabel({ ...base, cache_saved_usd: 0.006 })).toBe(
      '21.6k tokens · $0.072 · caching saved $0.0060',
    );
    expect(formatSummaryCostLabel({ ...base, cache_saved_usd: 0 })).toBe('21.6k tokens · $0.072');
    expect(formatSummaryCostLabel(base)).toBe('21.6k tokens · $0.072');
  });

  it('formats savings with four decimals under a dollar', () => {
    expect(formatSavedUsd(0.006)).toBe('$0.0060');
    expect(formatSavedUsd(0.000001)).toBe('<$0.0001');
    expect(formatSavedUsd(1.5)).toBe('$1.50');
  });

  it('names known Claude ids and passes other ids through', () => {
    expect(formatModelLabel('claude-sonnet-5-5')).toBe('Claude Sonnet 5.5');
    expect(formatModelLabel('claude-opus-5')).toBe('Claude Opus 5');
    expect(formatModelLabel('claude-fable-5-2')).toBe('Claude Fable 5.2');
    expect(formatModelLabel('claude-haiku-4-5-20251001, gpt-5.4-mini')).toBe(
      'Claude Haiku 4.5, gpt-5.4-mini',
    );
  });

  const record = (detail: Record<string, unknown>): PhaseRecord => ({
    phase: 'synthesise',
    label: 'Synthesising the answer',
    detail,
    tokens,
    cost: { usd: 0.012, local: false },
    ms: 10,
  });

  it('carries the model on the stage so the collapsed row can show it', () => {
    const [stage] = phaseToStages([record({ model: 'claude-sonnet-5-5' })], null);
    expect(stage?.model).toBe('Claude Sonnet 5.5');
    expect(stage?.body).toBeUndefined();
  });

  it('adds nothing for an older payload without a model', () => {
    const [stage] = phaseToStages([record({})], null);
    expect(stage?.body).toBeUndefined();
    expect(stage?.model).toBeUndefined();
  });
});

describe('phaseToStages for agent steps', () => {
  it('words each tool step and the one still running, and tolerates unknown tools', () => {
    const records = [
      { phase: 'semantic_search', label: '', detail: { query: 'invoice', results: 4 }, tokens: null, cost: null, ms: 1 },
      { phase: 'mystery', label: '', detail: {}, tokens: null, cost: null, ms: 1 },
    ] as unknown as Parameters<typeof phaseToStages>[0];
    expect(phaseToStages(records, 'answer').map((s) => s.label)).toEqual([
      "Searched 'invoice' · 4 results",
      'Looked something up',
      'Writing the answer',
    ]);
  });
});
