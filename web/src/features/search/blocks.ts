/**
 * Typed parts of an answer beside its prose: a headline figure, a table, a
 * chart, a timeline and a list of facts. The server sends them as plain data;
 * the app checks every field here and draws them itself, so a block that does
 * not read as one of these is left out and never shows broken.
 */

import type { SourceDocument } from '../../api/types';

/** A source by its number in the answer, as the prose's citations number it. */
export type Cites = number[];

export interface FigureBlock {
  type: 'figure';
  value: string;
  label: string;
  cites: Cites;
  delta: { text: string; tone: 'up' | 'down' | 'flat' } | null;
}

export type ColumnKind = 'text' | 'date' | 'money' | 'number';

export interface TableColumn {
  label: string;
  kind: ColumnKind;
}

export type Cell = string | number | null;

export interface TableBlock {
  type: 'table';
  title: string | null;
  /** Sources every row shares, shown once by the title instead of on each row. */
  cites: Cites;
  /** A currency code, present whenever a column holds money. */
  currency: string | null;
  columns: TableColumn[];
  rows: { cells: Cell[]; cites: Cites }[];
  /** The label of a total row; the sums are the app's own, never the model's. */
  total: { label: string; sums: (number | null)[] } | null;
}

export interface ChartPoint {
  label: string;
  /** Zero for a gap, which has no value to draw. */
  value: number;
  cites: Cites;
  /** Some documents of this period were not read or confirmed, so the value may be low. */
  partial: boolean;
  /** No document was found in this period; drawn as a break. */
  gap: boolean;
}

export interface ChartBlock {
  type: 'chart';
  kind: 'bar' | 'line';
  title: string | null;
  /** A currency code for amounts, or null for plain numbers. */
  currency: string | null;
  /** A unit for plain numbers ("kWh"), or null. */
  unit: string | null;
  points: ChartPoint[];
  highlight: number | null;
  /** The mean of the points, worked out here, when the answer asks for it. */
  average: number | null;
}

export interface TimelineBlock {
  type: 'timeline';
  title: string | null;
  events: { date: string; title: string; detail: string | null; cites: Cites }[];
}

export interface FactsBlock {
  type: 'facts';
  title: string | null;
  /** Sources every item shares, shown once by the title instead of on each item. */
  cites: Cites;
  items: { label: string; value: string; cites: Cites }[];
}

/** A figure the agent drew, as sanitised SVG text; shown only as an image, never as markup. */
export interface SvgBlock {
  type: 'svg';
  svg: string;
  title: string;
  caption: string | null;
}

export type Block = FigureBlock | TableBlock | ChartBlock | TimelineBlock | FactsBlock | SvgBlock;

const MAX_BLOCKS = 6;
const LOCALE = 'en-GB';

type Raw = Record<string, unknown>;

function isRecord(value: unknown): value is Raw {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** Control, text-direction and zero-width characters, which no plain label holds. */
const UNSAFE_CHARS = /[\p{Cc}\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]/u;

/** A trimmed string of at most `max` characters, or null. */
function text(value: unknown, max: number): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  return trimmed !== '' && trimmed.length <= max && !UNSAFE_CHARS.test(trimmed) ? trimmed : null;
}

/** Far past any amount a household document holds, and small enough that sums and averages of it stay finite. */
const MAX_MAGNITUDE = 1e12;
/** A non-zero value below this is noise that would flatten an axis. */
const MIN_MAGNITUDE = 1e-9;

function finite(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && Math.abs(value) <= MAX_MAGNITUDE &&
    (value === 0 || Math.abs(value) >= MIN_MAGNITUDE)
    ? value
    : null;
}

function currencyCode(value: unknown): string | null {
  if (typeof value !== 'string' || !/^[A-Z]{3}$/.test(value)) return null;
  try {
    new Intl.NumberFormat(LOCALE, { style: 'currency', currency: value });
    return value;
  } catch {
    return null;
  }
}

/** `YYYY-MM-DD` of a real calendar day, or null. */
function isoDay(value: unknown): string | null {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().startsWith(value) ? value : null;
}

function list(value: unknown, min: number, max: number): unknown[] | null {
  return Array.isArray(value) && value.length >= min && value.length <= max ? value : null;
}

export function formatMoney(value: number, currency: string, whole = false): string {
  return new Intl.NumberFormat(LOCALE, {
    style: 'currency',
    currency,
    ...(whole ? { maximumFractionDigits: 0, minimumFractionDigits: 0 } : {}),
  }).format(value);
}

export function formatNumber(value: number, unit: string | null = null): string {
  const n = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 2 }).format(value);
  return unit !== null ? `${n} ${unit}` : n;
}

/** The value of a chart point as words, in the chart's currency or unit. */
export function chartValue(block: ChartBlock, value: number, whole = false): string {
  return block.currency !== null
    ? formatMoney(value, block.currency, whole)
    : formatNumber(value, block.unit);
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** A period label as words: "2026-02" is "Feb 2026", "2026" stays; anything else is kept as sent. */
function periodWords(label: string): { month: string | null; year: string } | null {
  const m = /^(\d{4})-(0[1-9]|1[0-2])$/.exec(label);
  if (m !== null) return { month: MONTHS[Number(m[2]) - 1]!, year: m[1]! };
  return /^\d{4}$/.test(label) ? { month: null, year: label } : null;
}

/** A run of consecutive periods as words: "Feb–Mar 2026", "Dec 2025–Feb 2026", "2021–2023". */
function runWords(labels: string[]): string {
  const first = periodWords(labels[0]!);
  const last = periodWords(labels[labels.length - 1]!);
  if (first === null || last === null) return labels.join(', ');
  const start = first.month !== null ? `${first.month} ${first.year}` : first.year;
  const end = last.month !== null ? `${last.month} ${last.year}` : last.year;
  if (labels.length === 1) return start;
  if (first.year === last.year && first.month !== null && last.month !== null) {
    return `${first.month}–${last.month} ${first.year}`;
  }
  return `${start}–${end}`;
}

/**
 * What a chart leaves out, in words, so no gap or unfinished period is shown by
 * shape or tone alone: the empty stretches, then the periods with unconfirmed amounts.
 */
export function chartNotes(block: ChartBlock): string[] {
  const notes: string[] = [];
  const runs: string[][] = [];
  let open = false;
  for (const p of block.points) {
    if (!p.gap) {
      open = false;
    } else if (open) {
      runs[runs.length - 1]!.push(p.label);
    } else {
      runs.push([p.label]);
      open = true;
    }
  }
  if (runs.length > 0) notes.push(`No documents found for ${runs.map(runWords).join(', ')}`);
  const partial = block.points.filter((p) => p.partial);
  const read = block.points.filter((p) => !p.gap);
  if (partial.length > 0 && partial.length === read.length) {
    notes.push('Some amounts in every period are not confirmed');
  } else if (partial.length > 0) {
    notes.push(`Some amounts in ${partial.map((p) => runWords([p.label])).join(', ')} not confirmed`);
  }
  return notes;
}

/**
 * Moves the sources every part shares up to the block, when it has a title to
 * carry them: one badge by the title reads calmer than the same one on each row.
 */
function hoist<T extends { cites: Cites }>(title: string | null, parts: T[]): { cites: Cites; parts: T[] } {
  const first = parts[0]?.cites ?? [];
  const same = parts.every((p) => p.cites.length === first.length && p.cites.every((n, i) => n === first[i]));
  if (title === null || first.length === 0 || !same) return { cites: [], parts };
  return { cites: first, parts: parts.map((p) => ({ ...p, cites: [] })) };
}

function readFigure(raw: Raw, cite: (v: unknown) => Cites): FigureBlock | null {
  const value = text(raw['value'], 32);
  const label = text(raw['label'], 120);
  if (value === null || label === null) return null;
  const delta = isRecord(raw['delta']) ? raw['delta'] : null;
  const deltaText = delta !== null ? text(delta['text'], 60) : null;
  const tone =
    delta !== null && (delta['tone'] === 'up' || delta['tone'] === 'down') ? delta['tone'] : 'flat';
  return {
    type: 'figure',
    value,
    label,
    cites: cite(raw['cite']),
    delta: deltaText !== null ? { text: deltaText, tone } : null,
  };
}

const KINDS: readonly ColumnKind[] = ['text', 'date', 'money', 'number'];

function readTable(raw: Raw, cite: (v: unknown) => Cites): TableBlock | null {
  const rawColumns = list(raw['columns'], 1, 6);
  const rawRows = list(raw['rows'], 1, 50);
  if (rawColumns === null || rawRows === null) return null;
  const columns: TableColumn[] = [];
  for (const column of rawColumns) {
    const label = isRecord(column) ? text(column['label'], 40) : null;
    if (label === null || !isRecord(column)) return null;
    const kind = KINDS.find((k) => k === column['kind']) ?? 'text';
    columns.push({ label, kind });
  }
  const currency = currencyCode(raw['currency']);
  if (currency === null && columns.some((c) => c.kind === 'money')) return null;

  const rows: TableBlock['rows'] = [];
  for (const row of rawRows) {
    if (!isRecord(row) || !Array.isArray(row['cells']) || row['cells'].length !== columns.length)
      return null;
    const cells: Cell[] = [];
    for (const [i, cell] of row['cells'].entries()) {
      const kind = columns[i]!.kind;
      if (cell === null) cells.push(null);
      else if (kind === 'money' || kind === 'number') {
        const n = finite(cell);
        if (n === null) return null;
        cells.push(n);
      } else if (kind === 'date') {
        const day = isoDay(cell);
        if (day === null) return null;
        cells.push(day);
      } else {
        const value = text(cell, 80);
        if (value === null) return null;
        cells.push(value);
      }
    }
    rows.push({ cells, cites: cite(row['cite']) });
  }

  let total: TableBlock['total'] = null;
  const totalLabel = isRecord(raw['total']) ? text(raw['total']['label'], 40) : null;
  if (totalLabel !== null && rows.length > 1) {
    const sums = columns.map((column, i) =>
      column.kind === 'money' || column.kind === 'number'
        ? rows.reduce((sum, row) => sum + ((row.cells[i] as number | null) ?? 0), 0)
        : null,
    );
    // Money adds in cents, so a total never shows a float's stray digit.
    const rounded = sums.map((sum, i) =>
      sum !== null && columns[i]!.kind === 'money' ? Math.round(sum * 100) / 100 : sum,
    );
    if (rounded.some((sum) => sum !== null)) total = { label: totalLabel, sums: rounded };
  }
  const title = text(raw['title'], 80);
  const shared = hoist(title, rows);
  return { type: 'table', title, cites: shared.cites, currency, columns, rows: shared.parts, total };
}

function readChart(raw: Raw, cite: (v: unknown) => Cites): ChartBlock | null {
  const kind = raw['kind'] === 'bar' || raw['kind'] === 'line' ? raw['kind'] : null;
  const rawPoints = list(raw['points'], 3, 24);
  if (kind === null || rawPoints === null) return null;
  const points: ChartPoint[] = [];
  for (const point of rawPoints) {
    const label = isRecord(point) ? text(point['label'], 12) : null;
    if (label === null || !isRecord(point)) return null;
    if (point['gap'] === true) {
      if (point['value'] !== null) return null;
      points.push({ label, value: 0, cites: [], partial: false, gap: true });
      continue;
    }
    const value = finite(point['value']);
    if (value === null) return null;
    points.push({ label, value, cites: cite(point['cite']), partial: point['partial'] === true, gap: false });
  }
  const read = points.filter((p) => !p.gap);
  if (read.length === 0) return null;
  // A bar starts at zero, so a negative amount has no honest bar.
  if (kind === 'bar' && read.some((p) => p.value < 0)) return null;
  const currency = currencyCode(raw['currency']);
  const highlightLabel = text(raw['highlight'], 12);
  const highlight =
    highlightLabel !== null ? points.findIndex((p) => p.label === highlightLabel) : -1;
  return {
    type: 'chart',
    kind,
    title: text(raw['title'], 80),
    currency,
    unit: currency === null ? text(raw['unit'], 12) : null,
    points,
    highlight: highlight >= 0 ? highlight : null,
    average:
      raw['average'] === true ? read.reduce((sum, p) => sum + p.value, 0) / read.length : null,
  };
}

function readTimeline(raw: Raw, cite: (v: unknown) => Cites): TimelineBlock | null {
  const rawEvents = list(raw['events'], 1, 20);
  if (rawEvents === null) return null;
  const events: TimelineBlock['events'] = [];
  for (const event of rawEvents) {
    if (!isRecord(event)) return null;
    const date = isoDay(event['date']);
    const title = text(event['title'], 120);
    if (date === null || title === null) return null;
    events.push({ date, title, detail: text(event['detail'], 200), cites: cite(event['cite']) });
  }
  events.sort((a, b) => a.date.localeCompare(b.date));
  return { type: 'timeline', title: text(raw['title'], 80), events };
}

function readFacts(raw: Raw, cite: (v: unknown) => Cites): FactsBlock | null {
  const rawItems = list(raw['items'], 1, 12);
  if (rawItems === null) return null;
  const items: FactsBlock['items'] = [];
  for (const item of rawItems) {
    const label = isRecord(item) ? text(item['label'], 40) : null;
    const value = isRecord(item) ? text(item['value'], 80) : null;
    if (label === null || value === null || !isRecord(item)) return null;
    items.push({ label, value, cites: cite(item['cite']) });
  }
  const title = text(raw['title'], 80);
  const shared = hoist(title, items);
  return { type: 'facts', title, cites: shared.cites, items: shared.parts };
}

/** The server's own cap on a figure's text. */
export const MAX_SVG_CHARS = 200_000;

function readSvg(raw: Raw): SvgBlock | null {
  const svg = raw['svg'];
  const title = text(raw['title'], 120);
  if (typeof svg !== 'string' || title === null) return null;
  if (svg.length > MAX_SVG_CHARS || !svg.trimStart().startsWith('<svg')) return null;
  const caption = raw['caption'] === undefined || raw['caption'] === null ? null : text(raw['caption'], 300);
  return { type: 'svg', svg, title, caption };
}

const READERS: Record<Block['type'], (raw: Raw, cite: (v: unknown) => Cites) => Block | null> = {
  figure: readFigure,
  table: readTable,
  chart: readChart,
  timeline: readTimeline,
  facts: readFacts,
  svg: readSvg,
};

/**
 * The blocks of an answer that are whole and well formed, in order, with at
 * most one figure. `cite` lists hold document ids, as the prose's `[id]`
 * markers do; each becomes that source's number, and one for a document not
 * among the sources is dropped.
 */
export function readBlocks(raw: unknown, sources: readonly SourceDocument[]): Block[] {
  if (!Array.isArray(raw)) return [];
  const numberOf = new Map(sources.map((s, i) => [s.document_id, i + 1]));
  const cite = (value: unknown): Cites => {
    if (!Array.isArray(value)) return [];
    const numbers = value.flatMap((id) =>
      typeof id === 'number' && numberOf.has(id) ? [numberOf.get(id)!] : [],
    );
    return [...new Set(numbers)];
  };
  const blocks: Block[] = [];
  for (const item of raw) {
    if (!isRecord(item)) continue;
    // The figure may be tagged by `kind`, since a chart's own `kind` already means bar or line.
    const type = item['type'] ?? (item['kind'] === 'svg' ? 'svg' : undefined);
    if (typeof type !== 'string' || !Object.hasOwn(READERS, type)) continue;
    const block = READERS[type as Block['type']](item, cite);
    if (block === null) continue;
    if (block.type === 'figure' && blocks.some((b) => b.type === 'figure')) continue;
    blocks.push(block);
    if (blocks.length === MAX_BLOCKS) break;
  }
  return blocks;
}

/** Tick values for an axis from zero past `max`: zero and two or three round steps. */
export function axisTicks(max: number): number[] {
  if (!(max > 0) || !Number.isFinite(max)) return [0];
  const rough = max / 3;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const step =
    [1, 2, 2.5, 5, 10].map((m) => m * magnitude).find((s) => s >= rough) ?? 10 * magnitude;
  if (!(step > 0) || !Number.isFinite(step)) return [0];
  const ticks: number[] = [];
  for (let t = 0; t < max + step && ticks.length < 20; t += step) ticks.push(Math.round(t * 1e6) / 1e6);
  return ticks;
}
