/** The agent's tool steps in plain words, for the live rail and the trace. */

const LEGACY_PHASES: ReadonlySet<string> = new Set([
  'plan', 'resolve', 'retrieve', 'gate', 'judge', 'note', 'order', 'synthesise', 'replan', 'refine', 'cache', 'match', 'read',
]);

/** True for anything but a phase of the old pipeline, which an old server may still send. */
export function isToolPhase(phase: string): boolean {
  return !LEGACY_PHASES.has(phase);
}

function plural(count: number, noun: string): string {
  return `${count.toLocaleString('en-GB')} ${noun}${count === 1 ? '' : 's'}`;
}

function characters(chars: number): string {
  return chars >= 1000 ? `${Math.round(chars / 1000).toLocaleString('en-GB')}k characters` : plural(chars, 'character');
}

function text(detail: Record<string, unknown>, key: string): string | null {
  const value = detail[key];
  return typeof value === 'string' && value.trim() !== '' ? value.trim() : null;
}

function whole(detail: Record<string, unknown>, key: string): number | null {
  const value = detail[key];
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

function withCount(head: string, count: number | null, noun: string): string {
  return count === null ? head : `${head} · ${plural(count, noun)}`;
}

function notRun(phase: string, query: string | null): string | null {
  const quoted = query !== null ? ` '${query}'` : '';
  switch (phase) {
    case 'semantic_search':
      return query !== null ? `Did not search${quoted}` : 'Did not search the archive';
    case 'keyword_search':
      return query !== null ? `Did not look up keywords${quoted}` : 'Did not look up documents';
    case 'fetch_documents':
      return 'Did not read documents';
    default:
      return null;
  }
}

/** What a finished step did, as one line. Any detail key may be missing or oddly typed. */
export function toolStepSummary(phase: string, detail: Record<string, unknown>): string {
  const query = text(detail, 'query');
  if (detail['not_run'] === true) {
    const skipped = notRun(phase, query);
    if (skipped !== null) return `${skipped}: limit reached`;
  }
  switch (phase) {
    case 'semantic_search':
      return withCount(query !== null ? `Searched '${query}'` : 'Searched the archive', whole(detail, 'results'), 'result');
    case 'keyword_search':
      return withCount(
        query !== null ? `Looked up keywords '${query}'` : 'Looked up documents',
        whole(detail, 'results'),
        'document',
      );
    case 'fetch_documents': {
      const ids = detail['document_ids'];
      const count = Array.isArray(ids) ? ids.length : whole(detail, 'results');
      const chars = whole(detail, 'chars');
      const head = count === null ? 'Read documents' : `Read ${plural(count, 'document')}`;
      return chars !== null && chars > 0 ? `${head} · ${characters(chars)}` : head;
    }
    case 'list_filters':
      return 'Listed filters';
    case 'answer':
      return 'Wrote the answer';
    default:
      // A tool's id is not words a person reads.
      return 'Looked something up';
  }
}

/** What a step is doing while it runs. */
export function toolStepRunning(phase: string): string {
  switch (phase) {
    case 'semantic_search':
      return 'Searching your documents';
    case 'keyword_search':
      return 'Looking up keywords';
    case 'fetch_documents':
      return 'Reading documents';
    case 'list_filters':
      return 'Checking the filters';
    case 'answer':
      return 'Writing the answer';
    default:
      return 'Looking something up';
  }
}
