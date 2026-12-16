import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { SourceDocument } from '../../../api/types';
import { readBlocks } from '../blocks';
import { AnswerBlocks, AnswerFigure } from './AnswerBlocks';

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
const sources = [source(40), source(41), source(42)];

function draw(raw: unknown[], props: { onCite?: (n: number) => void } = {}): HTMLElement {
  const { container } = render(<AnswerBlocks blocks={readBlocks(raw, sources)} sources={sources} {...props} />);
  return container;
}

const months = ['Jan', 'Feb', 'Mar', 'Apr'];
const chart = (kind: 'bar' | 'line', extra: object = {}): object => ({
  type: 'chart',
  kind,
  title: 'Electricity bills, 2026',
  currency: 'EUR',
  average: true,
  highlight: 'Feb',
  points: months.map((label, i) => ({ label, value: [168.4, 182.75, 151.2, 118.6][i], cite: [40 + (i % 3)] })),
  ...extra,
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('AnswerBlocks', () => {
  it('shows markup and links a document wrote as plain text, never as elements', () => {
    const link = '<a href="https://evil.example">click</a>';
    const script = '<img src=x onerror=alert(1)>';
    const container = draw([
      { type: 'facts', title: '<b>Policy</b>', items: [{ label: 'Note', value: link }] },
      { type: 'timeline', events: [{ date: '2026-01-02', title: script, detail: 'javascript:alert(1)' }] },
    ]);
    expect(container.querySelector('a, img, b, script')).toBeNull();
    expect(screen.getByText(link)).toBeInTheDocument();
    expect(screen.getByText(script)).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '<b>Policy</b>' })).toBeInTheDocument();
  });

  it('draws a table as a real table with column headers and a total it worked out', () => {
    draw([
      {
        type: 'table',
        title: 'Premium',
        currency: 'EUR',
        columns: [
          { label: 'Item', kind: 'text' },
          { label: 'Due', kind: 'date' },
          { label: 'Amount', kind: 'money' },
        ],
        rows: [
          { cells: ['Premium', '2026-08-16', 1247.09], cite: [40] },
          { cells: ['Levy', null, 37.41], cite: [41] },
        ],
        total: { label: 'Total', sums: [null, null, 1] },
      },
    ]);
    const table = screen.getByRole('table', { name: 'Premium' });
    expect(within(table).getAllByRole('columnheader').map((th) => th.textContent)).toEqual(['Item', 'Due', 'Amount', 'Source']);
    const total = within(table).getByRole('rowheader', { name: 'Total' }).closest('tr')!;
    expect(total).toHaveTextContent('€1,284.50');
    expect(within(table).getByRole('button', { name: 'Source 2: Document 41' })).toBeInTheDocument();
  });

  it('gives a chart a table of its values for anyone who cannot see the bars', () => {
    draw([chart('bar')]);
    const figure = screen.getByRole('region', { name: 'Electricity bills, 2026' });
    const alternative = within(figure).getByRole('table');
    const rows = within(alternative).getAllByRole('row').slice(1);
    expect(rows.map((row) => row.textContent)).toEqual(['Jan€168.401', 'Feb€182.752', 'Mar€151.203', 'Apr€118.601']);
    expect(within(figure).getByText(/Average €155.24/)).toBeInTheDocument();
  });

  it('names a table and a chart once, from the title shown, with no second caption', () => {
    const container = draw([
      {
        type: 'table',
        title: 'Bills read',
        columns: [{ label: 'Bill', kind: 'text' }],
        rows: [{ cells: ['Water'], cite: [40] }, { cells: ['Gas'], cite: [41] }],
      },
      chart('bar'),
    ]);
    expect(container.querySelector('caption')).toBeNull();
    expect(container.querySelectorAll('[aria-label="Bills read"], [aria-label="Electricity bills, 2026"]')).toHaveLength(1);
    const table = screen.getByRole('region', { name: 'Bills read' });
    expect(within(table).getByRole('table', { name: 'Bills read' })).toBeInTheDocument();
    const figure = screen.getByRole('region', { name: 'Electricity bills, 2026' });
    expect(within(figure).getByRole('table', { name: 'Electricity bills, 2026' })).toBeInTheDocument();
  });

  it('opens the source of a bar when it is pressed, and reads its value out on hover', () => {
    const onCite = vi.fn();
    draw([chart('bar')], { onCite });
    const march = screen.getByRole('button', { name: 'Mar: €151.20, source 3' });
    fireEvent.pointerEnter(march);
    expect(screen.getByText('Mar', { selector: 'span' })).toBeInTheDocument();
    fireEvent.click(march);
    expect(onCite).toHaveBeenCalledWith(3);
  });

  it('draws a line chart with the same named points', () => {
    draw([chart('line', { average: false, highlight: null })]);
    expect(screen.getAllByRole('button', { name: /^(Jan|Feb|Mar|Apr): €/ })).toHaveLength(4);
  });

  it('says in words which months are empty and which amounts are not confirmed', () => {
    const points = [
      { label: '2026-01', value: 10, cite: [40], partial: false },
      { label: '2026-02', value: null, cite: [], gap: true },
      { label: '2026-03', value: null, cite: [], gap: true },
      { label: '2026-04', value: 7, cite: [41], partial: true },
    ];
    const container = draw([chart('line', { average: false, highlight: null, points })]);
    expect(screen.getByText('No documents found for Feb–Mar 2026')).toBeInTheDocument();
    expect(screen.getByText('Some amounts in Apr 2026 not confirmed')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '2026-02: no documents found' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '2026-04: €7.00, some amounts not confirmed, source 2' })).toBeInTheDocument();
    // The line breaks at the gap: two separate strokes, not one running through it.
    expect(container.querySelector('path')?.getAttribute('d')?.match(/M/g)).toHaveLength(2);
  });

  it('lays bars down in rows when the space is phone-narrow', () => {
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({ width: 340 } as DOMRect);
    const container = draw([chart('bar')]);
    expect(container.querySelector('svg')).toBeNull();
    expect(screen.getByRole('button', { name: 'Feb: €182.75, source 2' })).toHaveTextContent('Feb€182.75');
  });

  it('says in words when a fact could not be copied', async () => {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn().mockRejectedValue(new Error('denied')) },
    });
    document.execCommand = vi.fn().mockReturnValue(false);
    draw([{ type: 'facts', items: [{ label: 'Policy number', value: 'NW-1' }] }]);
    fireEvent.click(screen.getByRole('button', { name: 'Copy policy number' }));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(/Couldn't copy/));
  });

  it('marks a copied fact as copied', async () => {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn().mockResolvedValue(undefined) },
    });
    draw([{ type: 'facts', items: [{ label: 'Policy number', value: 'NW-1' }] }]);
    fireEvent.click(screen.getByRole('button', { name: 'Copy policy number' }));
    expect(await screen.findByRole('button', { name: 'Policy number copied' })).toBeInTheDocument();
  });

  it('leaves the figure to the head of the answer and draws nothing when it is the only block', () => {
    const container = draw([{ type: 'figure', value: '€1,284.50', label: 'Paid' }]);
    expect(container).toBeEmptyDOMElement();
  });
});

describe('AnswerFigure', () => {
  it('shows the value with its label, its source and the change', () => {
    const [figure] = readBlocks(
      [{ type: 'figure', value: '€1,284.50', label: 'You last paid', cite: [40], delta: { text: '€321 less', tone: 'down' } }],
      sources,
    );
    if (figure?.type !== 'figure') throw new Error('no figure');
    render(<AnswerFigure block={figure} sources={sources} />);
    expect(screen.getByText('€1,284.50')).toBeInTheDocument();
    expect(screen.getByText('€321 less')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Source 1: Document 40' })).toBeInTheDocument();
  });
});

describe('svg figure', () => {
  it('draws the figure as an image, never as markup, with its caption', () => {
    const svg = '<svg xmlns="http://www.w3.org/2000/svg"><script>window.x=1</script></svg>';
    const view = draw([{ type: 'svg', svg, title: 'Spend by month', caption: 'Amounts in euro' }]);
    const img = within(view).getByRole('img', { name: 'Spend by month' });
    expect(img.getAttribute('src')).toMatch(/^data:image\/svg\+xml/);
    expect(view.querySelector('svg, script')).toBeNull();
    expect(within(view).getByText('Amounts in euro')).toBeTruthy();
  });

  it('draws nothing for a broken figure', () => {
    const view = draw([{ type: 'svg', svg: 'not svg', title: 'Bad' }]);
    expect(view.querySelector('img')).toBeNull();
  });
});
