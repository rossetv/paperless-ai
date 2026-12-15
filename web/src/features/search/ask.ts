/**
 * The Ask thread's wire additions and the pure rules behind it: which turns go
 * back as history, how a document scope is bounded, what a turn's outcome is,
 * and how its answer text becomes words and citations.
 */

import type {
  FilterRequest,
  PhaseRecord,
  SearchPhase,
  SearchRequest,
  SearchResponse,
  SourceDocument,
} from '../../api/types';

/** How many earlier turns a follow-up carries; the server refuses more. */
export const MAX_HISTORY_TURNS = 3;
/** How many documents a question can be kept to; the server refuses more. */
export const MAX_SCOPE_DOCUMENTS = 50;
// The server's own bounds on one history turn.
const MAX_HISTORY_QUESTION_CHARS = 4000;
const MAX_HISTORY_ANSWER_CHARS = 8000;

export type AnswerStatus = 'direct' | 'partial' | 'not_found';

/** A quote of the part of a source the answer used. */
export interface CitedPassage {
  text: string;
  page_hint: number | null;
}

export interface AskSource extends SourceDocument {
  /** Absent from servers that predate cited passages. */
  passages?: CitedPassage[];
}

export interface AskResponse extends SearchResponse {
  sources: AskSource[];
  /** Absent from servers that predate it, which only ever answered directly. */
  answer_status?: AnswerStatus;
  standalone_query?: string | null;
}

/**
 * Router state of a document opened from an answer, beside `?cite=<n>` in its
 * URL: the passages of source n that the answer used, for the page to mark.
 */
export interface CitationState {
  passages: CitedPassage[];
}

export interface HistoryTurn {
  question: string;
  answer: string;
}

/** The search request with a follow-up's history and a document scope. */
export interface AskRequest extends SearchRequest {
  filters: FilterRequest & { document_ids?: number[] };
  history?: HistoryTurn[];
}

/** A finished turn of the thread. */
export interface AskTurn {
  question: string;
  /** The documents the question was kept to; empty for the whole archive. */
  documentIds: number[];
  result: AskResponse;
}

/** The body for one question: scope and history are sent only when there are some. */
export function buildAskRequest(
  query: string,
  filters: FilterRequest,
  documentIds: number[],
  history: HistoryTurn[],
): AskRequest {
  const ids = scopeIds(documentIds);
  return {
    query,
    filters: ids.length > 0 ? { ...filters, document_ids: ids } : filters,
    ...(history.length > 0 ? { history } : {}),
  };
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

export type Paragraph = Unit[];

const MARKER = /\[(\d+(?:\s*,\s*\d+)*)\]/g;

/** Plain and `**bold**` runs; an unpaired marker stays text. */
function boldRuns(text: string): { bold: boolean; value: string }[] {
  return text.split(/\*\*(\S(?:[^]*?\S)?)\*\*/).map((value, i) => ({ bold: i % 2 === 1, value }));
}

/**
 * Splits an answer into paragraphs of words and citations. `[id]` markers
 * become numbered citations of the source with that id; one for a document
 * not among the sources stays as text, unless `dropUnknown`, which drops it.
 */
export function readAnswer(
  answer: string,
  sources: readonly SourceDocument[],
  dropUnknown = false,
): Paragraph[] {
  const numberOf = new Map(sources.map((s, i) => [s.document_id, i + 1]));
  return answer
    .split(/\n\s*\n/)
    .map((block) => block.trim())
    .filter((block) => block !== '')
    .map((block) => {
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
      for (const run of boldRuns(block)) {
        let last = 0;
        for (const match of run.value.matchAll(MARKER)) {
          addText(run.value.slice(last, match.index), run.bold);
          last = match.index + match[0].length;
          const ids = (match[1] ?? '').split(',').map((id) => Number.parseInt(id.trim(), 10));
          const known = ids.map((id) => numberOf.get(id));
          if (known.every((n) => n !== undefined)) {
            const cites = known.map((n) => ({ kind: 'cite', n }) as Cite);
            // A citation sits after the word before it, whatever space came between.
            const host = units[units.length - 1];
            if (host !== undefined) host.cites.push(...cites);
            else units.push({ word: null, cites, spaced: false });
            spaced = false;
          } else if (!dropUnknown) {
            addText(match[0], run.bold);
          }
        }
        addText(run.value.slice(last), run.bold);
      }
      return units;
    })
    .filter((units) => units.length > 0);
}

/** The answer as plain text for the clipboard: bold marks gone, citations as their numbers. */
export function plainAnswer(answer: string, sources: readonly SourceDocument[], dropUnknown = false): string {
  return readAnswer(answer, sources, dropUnknown)
    .map((units) =>
      units
        .map((unit) => {
          const cites = unit.cites.map((cite) => ` [${cite.n}]`).join('');
          return `${unit.spaced ? ' ' : ''}${unit.word?.text ?? ''}${cites}`;
        })
        .join('')
        .trim(),
    )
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

/**
 * The few plain steps a search shows while it runs, from the pipeline's
 * phases: searching, reading what was found, looking further, writing.
 */
export function progressSteps(
  records: readonly PhaseRecord[],
  active: SearchPhase | null,
  documentCount: number | null,
): ProgressStep[] {
  const ran = (phase: SearchPhase): boolean => active === phase || records.some((r) => r.phase === phase);

  if (ran('cache')) {
    return [{ key: 'cache', label: 'Found this answer from earlier', done: lastRecord(records, 'cache') !== undefined }];
  }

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
  if (ran('gate') || ran('judge') || writing) {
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
