/**
 * The pure rules behind the Ask thread: which turns go
 * back as history, how a document scope is bounded, what a turn's outcome is,
 * and how its answer text becomes words and citations.
 */

import type { FilterRequest, PhaseProgress, PhaseRecord, SearchPhase, SourceDocument } from '../../api/types';
import { isToolPhase, toolStepRunning, toolStepSummary } from './trace/toolSteps';
import type { AnswerStatus, AskRequest, AskResponse, AskSource, HistoryTurn } from '../../api/ask';

/** How many earlier turns a follow-up carries; the server refuses more. */
export const MAX_HISTORY_TURNS = 3;
/** How many documents a question can be kept to; the server refuses more. */
export const MAX_SCOPE_DOCUMENTS = 50;
// The server's own bounds on one history turn.
const MAX_HISTORY_QUESTION_CHARS = 4000;
const MAX_HISTORY_ANSWER_CHARS = 8000;

/** A finished turn of the thread. */
export interface AskTurn {
  question: string;
  /** The documents the question was kept to; empty for the whole archive. */
  documentIds: number[];
  /** The filters the question was asked under. */
  filters: FilterRequest;
  result: AskResponse;
}

/** The body for one question: scope, history and a read limit are sent only when there are some. */
export function buildAskRequest(
  query: string,
  filters: FilterRequest,
  documentIds: number[],
  history: HistoryTurn[],
  readLimit?: number,
  conversationId?: string,
): AskRequest {
  const ids = scopeIds(documentIds);
  return {
    query,
    filters: ids.length > 0 ? { ...filters, document_ids: ids } : filters,
    ...(history.length > 0 ? { history } : {}),
    ...(conversationId !== undefined ? { conversation_id: conversationId } : {}),
    ...(readLimit !== undefined ? { read_limit: readLimit } : {}),
  };
}

/** The conversation the latest answer belongs to, for a follow-up to continue; none for a new question. */
export function conversationIdOf(turns: AskTurn[]): string | undefined {
  const id = turns[turns.length - 1]?.result.conversation_id;
  return typeof id === 'string' && id !== '' ? id : undefined;
}

/** The last turns, bounded as the server accepts them, for a follow-up to be read against. */
export function historyOf(turns: AskTurn[]): HistoryTurn[] {
  return turns
    .filter((turn) => turn.question.trim() !== '' && turn.result.answer.trim() !== '')
    .slice(-MAX_HISTORY_TURNS)
    .map((turn) => ({
      question: turn.question.slice(0, MAX_HISTORY_QUESTION_CHARS),
      answer: turn.result.answer.slice(0, MAX_HISTORY_ANSWER_CHARS),
    }));
}

/** Positive whole ids, each once, at most as many as a question can be kept to. */
export function scopeIds(ids: readonly number[]): number[] {
  const seen = new Set<number>();
  for (const id of ids) {
    if (Number.isInteger(id) && id > 0) seen.add(id);
    if (seen.size === MAX_SCOPE_DOCUMENTS) break;
  }
  return [...seen];
}

/** What a finished turn came to. */
export type TurnOutcome = AnswerStatus | 'clarify';

export function turnOutcome(result: AskResponse): TurnOutcome {
  if (result.outcome_kind === 'clarify') return 'clarify';
  if (result.outcome_kind === 'no_match') return 'not_found';
  return result.answer_status ?? 'direct';
}

/** The sources a turn shows: none when the documents did not answer it, so nothing unrelated is offered. */
export function shownSources(result: AskResponse): AskSource[] {
  const outcome = turnOutcome(result);
  return outcome === 'direct' || outcome === 'partial' ? result.sources : [];
}

export function plural(count: number, noun: string): string {
  return `${count.toLocaleString('en-GB')} ${noun}${count === 1 ? '' : 's'}`;
}

// ---------- the answer text ----------

export interface Word {
  kind: 'word';
  text: string;
  bold: boolean;
}

export interface Cite {
  kind: 'cite';
  /** 1-based, the source's place in the list. */
  n: number;
}

/** A word and the citations that follow it, kept on one line together. */
export interface Unit {
  word: Word | null;
  cites: Cite[];
  /** Whether whitespace comes before it. */
  spaced: boolean;
}

/** One run of the answer text, laid out as the model wrote it. */
export type TextBlock =
  /** Lines of words, a single newline ending each. */
  | { kind: 'paragraph'; lines: Unit[][] }
  | { kind: 'heading'; units: Unit[] }
  /** One unit list per item; a numbered list counts on from `start`. */
  | { kind: 'list'; ordered: boolean; start: number; items: Unit[][] }
  /** One unit list per cell; the head and every row are as wide as the widest row. */
  | { kind: 'table'; head: Unit[][]; rows: Unit[][][] };

type ListBlock = Extract<TextBlock, { kind: 'list' }>;
type ParagraphBlock = Extract<TextBlock, { kind: 'paragraph' }>;

/**
 * `[7]`, `[7, 9]`, and the agent's own `[doc 7]`, `[doc 7, doc 9]`, `[docs 7; 9]`
 * and `[Doc #7]`, spaces allowed inside; the server reads the same forms.
 */
const MARKER = /\[\s*((?:docs?\s*)?#?\d+(?:\s*[,;]\s*(?:docs?\s*)?#?\d+)*)\s*\]/gi;

const HEADING = /^#{1,3}\s+(.*)$/;
const BULLET = /^\s*[-*]\s+(.*)$/;
const NUMBERED = /^\s*(\d{1,9})[.)]\s+(.*)$/;
const SEPARATOR_CELL = /^:?-+:?$/;

/** Plain and `**bold**` runs; an unpaired marker stays text. */
function boldRuns(text: string): { bold: boolean; value: string }[] {
  return text.split(/\*\*(\S(?:[^]*?\S)?)\*\*/).map((value, i) => ({ bold: i % 2 === 1, value }));
}

/** The cells of a pipe row, outer pipes dropped; `\|` is a pipe inside a cell. Null when it is no row. */
function pipeCells(line: string): string[] | null {
  const text = line.trim();
  if (!text.includes('|')) return null;
  return text
    .replace(/^\|/, '')
    .replace(/(?<!\\)\|$/, '')
    .split(/(?<!\\)\|/)
    .map((cell) => cell.replace(/\\\|/g, '|').trim());
}

function isSeparator(cells: string[] | null, width: number): boolean {
  return cells !== null && cells.length === width && cells.every((cell) => SEPARATOR_CELL.test(cell));
}

/** What one line of the answer is. */
type LineKind =
  | { kind: 'blank' }
  | { kind: 'heading'; text: string }
  | { kind: 'item'; ordered: boolean; number: number; text: string }
  | { kind: 'text'; text: string };

function lineKind(line: string): LineKind {
  if (line.trim() === '') return { kind: 'blank' };
  const heading = HEADING.exec(line.trim());
  if (heading) return { kind: 'heading', text: heading[1] ?? '' };
  const bullet = BULLET.exec(line);
  if (bullet) return { kind: 'item', ordered: false, number: 1, text: bullet[1] ?? '' };
  const numbered = NUMBERED.exec(line);
  if (numbered) return { kind: 'item', ordered: true, number: Number(numbered[1]), text: numbered[2] ?? '' };
  return { kind: 'text', text: line.trim() };
}

/**
 * Splits an answer into paragraphs, headings, lists and pipe tables of words
 * and citations, as the model writes them; anything else stays paragraph text.
 * `[id]` markers become numbered citations of the sources with those ids,
 * any other id in them dropped. A marker naming no source is dropped when it
 * is the agent's `[doc id]` or when `dropUnknown`; a bare `[id]` stays text.
 */
export function readAnswer(
  answer: string,
  sources: readonly SourceDocument[],
  dropUnknown = false,
): TextBlock[] {
  const numberOf = new Map(sources.map((s, i) => [s.document_id, i + 1]));
  const read = (text: string): Unit[] => readRuns(boldRuns(text), numberOf, dropUnknown);
  const lines = answer.split(/\r?\n/);
  const blocks: TextBlock[] = [];
  let paragraph: { texts: string[]; block: ParagraphBlock } | null = null;
  let list: ListBlock | null = null;

  const push = (block: TextBlock): void => {
    paragraph = null;
    list = null;
    blocks.push(block);
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i] ?? '';
    // A table: a pipe row with a separator row of as many cells under it.
    const head = pipeCells(line);
    if (head !== null && isSeparator(pipeCells(lines[i + 1] ?? ''), head.length)) {
      const cellRows: string[][] = [];
      i += 2;
      for (; i < lines.length; i++) {
        const cells = lines[i]?.trim() === '' ? null : pipeCells(lines[i] ?? '');
        if (cells === null) break;
        cellRows.push(cells);
      }
      i--;
      // As wide as its widest row, so a row longer than the head loses none of its words.
      const width = Math.max(head.length, ...cellRows.map((cells) => cells.length));
      const widen = (cells: string[]): Unit[][] => Array.from({ length: width }, (_, c) => read(cells[c] ?? ''));
      push({ kind: 'table', head: widen(head), rows: cellRows.map(widen) });
      continue;
    }
    const kind = lineKind(line);
    if (kind.kind === 'blank') {
      paragraph = null;
      list = null;
    } else if (kind.kind === 'heading') {
      const units = read(kind.text);
      if (units.length > 0) push({ kind: 'heading', units });
    } else if (kind.kind === 'item') {
      // Read through a fresh name: the closure above resets it, which narrowing cannot see.
      const open: ListBlock | null = list;
      if (open !== null && open.ordered === kind.ordered) {
        open.items.push(read(kind.text));
      } else {
        const made: ListBlock = { kind: 'list', ordered: kind.ordered, start: kind.number, items: [read(kind.text)] };
        push(made);
        list = made;
      }
    } else {
      const open: { texts: string[]; block: ParagraphBlock } | null = paragraph;
      if (open !== null) {
        open.texts.push(kind.text);
        open.block.lines = readLines(open.texts, numberOf, dropUnknown);
      } else {
        const units = read(kind.text);
        if (units.length === 0) continue;
        const made: ParagraphBlock = { kind: 'paragraph', lines: [units] };
        push(made);
        paragraph = { texts: [kind.text], block: made };
      }
    }
  }
  return blocks.filter((block) => block.kind !== 'list' || block.items.some((item) => item.length > 0));
}

/** The lines of one paragraph, read together so a bold pair may span them; a line left empty is dropped. */
function readLines(texts: readonly string[], numberOf: ReadonlyMap<number, number>, dropUnknown: boolean): Unit[][] {
  const lineRuns: { bold: boolean; value: string }[][] = [[]];
  for (const run of boldRuns(texts.join('\n'))) {
    run.value.split('\n').forEach((value, i) => {
      if (i > 0) lineRuns.push([]);
      lineRuns[lineRuns.length - 1]?.push({ bold: run.bold, value });
    });
  }
  return lineRuns.map((runs) => readRuns(runs, numberOf, dropUnknown)).filter((units) => units.length > 0);
}

/** Words and citations of one line, list item or cell, from its bold and plain runs. */
function readRuns(
  runs: readonly { bold: boolean; value: string }[],
  numberOf: ReadonlyMap<number, number>,
  dropUnknown: boolean,
): Unit[] {
  const units: Unit[] = [];
  let spaced = false;
  const addText = (value: string, bold: boolean): void => {
    for (const part of value.split(/(\s+)/)) {
      if (part === '') continue;
      if (/^\s+$/.test(part)) {
        spaced = units.length > 0;
        continue;
      }
      units.push({ word: { kind: 'word', text: part, bold }, cites: [], spaced });
      spaced = false;
    }
  };
  for (const run of runs) {
    let last = 0;
    for (const match of run.value.matchAll(MARKER)) {
      addText(run.value.slice(last, match.index), run.bold);
      last = match.index + match[0].length;
      const ids = (match[1] ?? '').split(/[,;]/).map((id) => Number.parseInt(id.replace(/\D/g, ''), 10));
      const known = ids.flatMap((id) => numberOf.get(id) ?? []);
      if (known.length > 0) {
        // The documents it names that are sources; any other is dropped.
        const cites = known.map((n) => ({ kind: 'cite', n }) as Cite);
        // A citation sits after the word before it, whatever space came between.
        const host = units[units.length - 1];
        if (host !== undefined) host.cites.push(...cites);
        else units.push({ word: null, cites, spaced: false });
        spaced = false;
      } else if (!dropUnknown && !/doc/i.test(match[0])) {
        // A bare [2024] may be a year; the agent's own [doc N] is never text.
        addText(match[0], run.bold);
      } else if (/^[,.;:!?)]/.test(run.value.slice(last))) {
        // Dropped: the punctuation after it closes up to the word before.
        spaced = false;
      }
    }
    addText(run.value.slice(last), run.bold);
  }
  return units;
}

/** Every unit of the answer, in reading order. */
export function answerUnits(blocks: readonly TextBlock[]): Unit[] {
  return blocks.flatMap((block) => {
    switch (block.kind) {
      case 'paragraph':
        return block.lines.flat();
      case 'heading':
        return block.units;
      case 'list':
        return block.items.flat();
      case 'table':
        return [...block.head.flat(), ...block.rows.flat(2)];
    }
  });
}

function plainUnits(units: readonly Unit[]): string {
  return units
    .map((unit) => {
      const cites = unit.cites.map((cite) => ` [${cite.n}]`).join('');
      return `${unit.spaced ? ' ' : ''}${unit.word?.text ?? ''}${cites}`;
    })
    .join('')
    .trim();
}

/** The answer as plain text for the clipboard: bold marks gone, citations as their numbers. */
export function plainAnswer(answer: string, sources: readonly SourceDocument[], dropUnknown = false): string {
  return readAnswer(answer, sources, dropUnknown)
    .map((block) => {
      switch (block.kind) {
        case 'paragraph':
          return block.lines.map(plainUnits).join('\n');
        case 'heading':
          return plainUnits(block.units);
        case 'list':
          return block.items
            .map((item, i) => `${block.ordered ? `${block.start + i}.` : '-'} ${plainUnits(item)}`)
            .join('\n');
        case 'table':
          return [block.head, ...block.rows].map((row) => row.map(plainUnits).join(' | ')).join('\n');
      }
    })
    .join('\n\n');
}

// ---------- live progress ----------

export interface ProgressStep {
  key: string;
  label: string;
  done: boolean;
}

function lastRecord(records: readonly PhaseRecord[], phase: SearchPhase): PhaseRecord | undefined {
  return [...records].reverse().find((record) => record.phase === phase);
}

function count(record: PhaseRecord | undefined, key: string): number | null {
  const value = record?.detail[key];
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/** How many have been checked, in tens, so a polite live region is not read out at every document. */
function inTens(done: number, total: number): number {
  return done >= total ? total : Math.floor(done / 10) * 10;
}

/**
 * The steps of a question that reads every matching document: what matched,
 * then how many have been checked. Each keeps its key as its words change, so
 * it updates in place.
 */
function setSteps(
  records: readonly PhaseRecord[],
  active: SearchPhase | null,
  progress: PhaseProgress | null,
): ProgressStep[] {
  const steps: ProgressStep[] = [];
  const matched = count(lastRecord(records, 'match'), 'matched') ?? 0;
  steps.push({
    key: 'search',
    label: matched === 0 ? 'Found nothing that matches' : `Found ${plural(matched, 'matching document')}`,
    done: true,
  });

  const read = lastRecord(records, 'read');
  if (read !== undefined) {
    steps.push({ key: 'read', label: `Checked ${plural(count(read, 'read') ?? 0, 'document')}`, done: true });
  } else if (progress?.phase === 'wait' && active !== 'synthesise') {
    steps.push({ key: 'read', label: 'Waiting for another question to finish', done: false });
  } else if (active === 'read' || progress?.phase === 'read') {
    const intent = lastRecord(records, 'plan')?.detail['intent'];
    let label: string;
    if (intent === 'latest' || intent === 'earliest') {
      label = `Checking the ${intent === 'latest' ? 'newest' : 'oldest'} documents`;
    } else if (progress?.phase === 'read' && progress.total > 0) {
      label = `Checking ${inTens(progress.done, progress.total).toLocaleString('en-GB')} of ${plural(progress.total, 'document')}`;
    } else {
      const reading = count(lastRecord(records, 'match'), 'reading');
      label = reading !== null && reading > 0 ? `Checking ${plural(reading, 'document')}` : 'Checking documents';
    }
    steps.push({ key: 'read', label, done: false });
  }

  if (active === 'synthesise' || lastRecord(records, 'synthesise') !== undefined) {
    steps.push({ key: 'write', label: 'Writing the answer', done: active !== 'synthesise' });
  }
  return steps;
}

/** One line per tool step the agent has taken, then the one it is taking. */
function toolProgressSteps(records: readonly PhaseRecord[], active: SearchPhase | null): ProgressStep[] {
  const steps: ProgressStep[] = records
    .filter((r) => isToolPhase(r.phase))
    .map((r, i) => ({ key: `step-${i}`, label: toolStepSummary(r.phase, r.detail ?? {}), done: true }));
  if (active !== null) steps.push({ key: `step-${steps.length}`, label: toolStepRunning(active), done: false });
  return steps;
}

/**
 * The few plain steps a search shows while it runs, from the pipeline's
 * phases: searching, noting or reading what was found, ordering it,
 * looking further, writing.
 */
export function progressSteps(
  records: readonly PhaseRecord[],
  active: SearchPhase | null,
  documentCount: number | null,
  progress: PhaseProgress | null = null,
): ProgressStep[] {
  if (active !== null ? isToolPhase(active) : records.some((r) => isToolPhase(r.phase))) {
    return toolProgressSteps(records, active);
  }
  const ran = (phase: SearchPhase): boolean => active === phase || records.some((r) => r.phase === phase);

  if (ran('cache')) {
    return [{ key: 'cache', label: 'Found this answer from earlier', done: lastRecord(records, 'cache') !== undefined }];
  }
  // A set question with nothing to read is answered the usual way, from its search.
  if (lastRecord(records, 'match') !== undefined && !ran('retrieve')) return setSteps(records, active, progress);

  const steps: ProgressStep[] = [];
  const retrieve = lastRecord(records, 'retrieve');
  if (retrieve === undefined) {
    steps.push({
      key: 'search',
      label: documentCount !== null && documentCount > 0 ? `Searching ${plural(documentCount, 'document')}` : 'Searching your documents',
      done: false,
    });
    return steps;
  }
  const passages = count(retrieve, 'chunk_count') ?? 0;
  const found = count(retrieve, 'doc_count') ?? 0;
  steps.push({
    key: 'search',
    label: passages === 0 ? 'Found nothing that matches' : `Found ${plural(passages, 'passage')} in ${plural(found, 'document')}`,
    done: true,
  });

  const writing = ran('synthesise');
  if (ran('note') || progress?.phase === 'note') {
    const note = lastRecord(records, 'note');
    if (note !== undefined) {
      steps.push({ key: 'note', label: `Noted ${plural(count(note, 'total') ?? count(note, 'done') ?? 0, 'document')}`, done: true });
    } else {
      steps.push({
        key: 'note',
        label:
          progress?.phase === 'note' && progress.total > 0
            ? `Noting ${inTens(progress.done, progress.total).toLocaleString('en-GB')} of ${plural(progress.total, 'document')}`
            : 'Noting the documents found',
        done: false,
      });
    }
    // Only the question-aware scan is worth a step; keeping the search's order takes no time.
    const order = lastRecord(records, 'order');
    if (order !== undefined ? order.detail['scanned'] === true : active === 'order') {
      steps.push({ key: 'order', label: order !== undefined ? 'Ordered them by the question' : 'Ordering them by the question', done: order !== undefined });
    }
  } else if (ran('gate') || ran('judge') || writing) {
    const judge = lastRecord(records, 'judge');
    const verdicts = judge?.detail['verdicts'];
    const kept = Array.isArray(verdicts)
      ? verdicts.filter((v) => typeof v === 'object' && v !== null && (v as { keep?: unknown }).keep === true).length
      : found;
    steps.push(
      writing
        ? { key: 'read', label: `Read ${plural(kept, 'document')}`, done: true }
        : { key: 'read', label: 'Reading the closest matches', done: false },
    );
  }
  if (ran('replan') || ran('refine')) {
    const looking = active === 'replan' || active === 'refine';
    steps.push({ key: 'further', label: looking ? 'Looking a little further' : 'Looked a little further', done: !looking });
  }
  if (writing) {
    steps.push({ key: 'write', label: 'Writing the answer', done: active !== 'synthesise' && lastRecord(records, 'synthesise') !== undefined });
  }
  return steps;
}
