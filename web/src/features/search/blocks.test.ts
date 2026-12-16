import { describe, expect, it } from 'vitest';
import type { SourceDocument } from '../../api/types';
import { axisTicks, readBlocks, type ChartBlock, type FactsBlock, type TableBlock } from './blocks';

const source = (id: number): SourceDocument => ({
  document_id: id,
  title: `Document ${id}`,
  correspondent: null,
  document_type: null,
  created: null,
  snippet: '',
  paperless_url: '',
  score: 1,
  relevance_tier: 'strong',
});
const sources = [source(40), source(41)];

const table = (extra: object = {}): object => ({
  type: 'table',
  currency: 'EUR',
  columns: [
    { label: 'Item', kind: 'text' },
    { label: 'Amount', kind: 'money' },
  ],
  rows: [
    { cells: ['Premium', 1247.09], cite: [40] },
    { cells: ['Levy', 37.41], cite: [41] },
  ],
  ...extra,
});

describe('readBlocks', () => {
  it('turns cited document ids into source numbers and drops ids not among the sources', () => {
    const [figure] = readBlocks([{ type: 'figure', value: '€1,284.50', label: 'Paid', cite: [41, 99, 40] }], sources);
    expect(figure).toMatchObject({ type: 'figure', cites: [2, 1] });
  });

  it('leaves out blocks of an unknown type or with a missing field, and keeps the rest in order', () => {
    const blocks = readBlocks(
      [{ type: 'html', html: '<b>x</b>' }, { type: 'figure', label: 'No value' }, 'text', table(), { type: 'facts', items: [{ label: 'Reg', value: '241-D-1' }] }],
      sources,
    );
    expect(blocks.map((b) => b.type)).toEqual(['table', 'facts']);
  });

  it('keeps only the first figure', () => {
    const blocks = readBlocks(
      [
        { type: 'figure', value: '1', label: 'a' },
        { type: 'figure', value: '2', label: 'b' },
      ],
      sources,
    );
    expect(blocks).toHaveLength(1);
  });

  it('works the total out from the rows and ignores a sum the model wrote', () => {
    const [block] = readBlocks([table({ total: { label: 'Total', sums: [null, 9999] } })], sources) as [TableBlock];
    expect(block.total).toEqual({ label: 'Total', sums: [null, 1284.5] });
  });

  it('drops a table whose row has the wrong number of cells or text in a money column', () => {
    const short = table({ rows: [{ cells: ['Premium'] }] });
    const words = table({ rows: [{ cells: ['Premium', '€1,247.09'] }] });
    expect(readBlocks([short, words], sources)).toEqual([]);
  });

  it('shows a source every item shares once, by the block title', () => {
    const [facts] = readBlocks(
      [{ type: 'facts', title: 'Policy', items: [{ label: 'A', value: '1', cite: [40] }, { label: 'B', value: '2', cite: [40] }] }],
      sources,
    ) as [FactsBlock];
    expect(facts.cites).toEqual([1]);
    expect(facts.items.every((item) => item.cites.length === 0)).toBe(true);
  });

  it('works the chart average out itself and refuses a bar below zero', () => {
    const points = [1, 2, 6].map((value, i) => ({ label: `P${i}`, value }));
    const [chart] = readBlocks([{ type: 'chart', kind: 'bar', average: true, highlight: 'P2', points }], sources) as [ChartBlock];
    expect(chart.average).toBe(3);
    expect(chart.highlight).toBe(2);
    expect(readBlocks([{ type: 'chart', kind: 'bar', points: [...points, { label: 'N', value: -1 }] }], sources)).toEqual([]);
  });

  it('drops a timeline event dated on a day that does not exist, and sorts the rest', () => {
    const bad = { type: 'timeline', events: [{ date: '2026-02-30', title: 'x' }] };
    const good = { type: 'timeline', events: [{ date: '2026-06-01', title: 'b' }, { date: '2026-01-01', title: 'a' }] };
    const blocks = readBlocks([bad, good], sources);
    expect(blocks).toHaveLength(1);
    expect(blocks[0]).toMatchObject({ events: [{ title: 'a' }, { title: 'b' }] });
  });

  it('drops a table with a money column but no currency it can name', () => {
    expect(readBlocks([table({ currency: 'euros' })], sources)).toEqual([]);
  });

  it('refuses an amount too large to add up honestly', () => {
    const points = [1, 2, 1e300].map((value, i) => ({ label: `P${i}`, value }));
    expect(readBlocks([{ type: 'chart', kind: 'line', average: true, points }], sources)).toEqual([]);
  });

  it('reads nothing from a value that is not a list', () => {
    expect(readBlocks({ type: 'figure', value: '1', label: 'a' }, sources)).toEqual([]);
    expect(readBlocks(null, sources)).toEqual([]);
  });

  it('keeps at most six blocks', () => {
    const facts = { type: 'facts', items: [{ label: 'A', value: '1' }] };
    expect(readBlocks(Array.from({ length: 9 }, () => facts), sources)).toHaveLength(6);
  });
});

describe('readBlocks unsafe input', () => {
  it('drops a figure whose text holds a direction override or a zero-width character', () => {
    for (const value of ['pay\u202eevil', 'a\u200bb', 'a\u2066b', 'a\u0085b', 'a\ufeffb']) {
      expect(readBlocks([{ type: 'figure', value, label: 'Total', cite: [40] }], sources)).toEqual([]);
    }
  });

  it('drops a chart whose values are tiny but not zero', () => {
    for (const tiny of [5e-324, 1e-323, 1e-10]) {
      const points = [tiny, tiny, tiny].map((value, i) => ({ label: `P${i}`, value }));
      expect(readBlocks([{ type: 'chart', kind: 'bar', points }], sources)).toEqual([]);
    }
  });
});

describe('axisTicks', () => {
  it('returns promptly for a tiny maximum', () => {
    expect(axisTicks(5e-324).length).toBeLessThanOrEqual(20);
    expect(axisTicks(1e-323).length).toBeLessThanOrEqual(20);
  });

  it('steps from zero past the largest value in round numbers', () => {
    expect(axisTicks(182.75)).toEqual([0, 100, 200]);
    expect(axisTicks(0)).toEqual([0]);
  });
});
