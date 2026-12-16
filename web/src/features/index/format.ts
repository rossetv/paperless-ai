import type { IndexStatusResponse, ReconcileCycle } from '../../api/types';

const SECOND = 1000;

/** "4 s ago", "3 min ago", then the date; for a heartbeat that should tick. */
export function heartbeatAge(iso: string, now: Date): string {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return '';
  const seconds = Math.max(0, Math.floor((now.getTime() - then) / SECOND));
  if (seconds < 60) return `${seconds} s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3600)} h ago`;
  return `${Math.floor(seconds / 86_400)} d ago`;
}

/** "14 Dec 2026, 09:41" in the viewer's time zone; empty when the value is not a date. */
export function formatWhen(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/** Whole seconds a cycle took, or null when its times do not say. */
export function cycleSeconds(cycle: ReconcileCycle): number | null {
  const taken =
    (new Date(cycle.finished_at).getTime() - new Date(cycle.started_at).getTime()) / SECOND;
  return Number.isFinite(taken) && taken >= 0 ? Math.round(taken) : null;
}

/**
 * Whether the cycle did its job. A sync where every document failed is not ok
 * whatever the server recorded, so an older server's "ok" cannot hide it.
 */
export function cycleOk(cycle: ReconcileCycle): boolean {
  if (!cycle.ok) return false;
  if (cycle.kind !== 'sync') return true;
  const { failed = 0, indexed = 0, metadata_only: metadataOnly = 0, skipped = 0 } = cycle.summary;
  return !(failed > 0 && indexed + metadataOnly + skipped === 0);
}

const SUMMARY_LABELS: Record<string, string> = {
  indexed: 'indexed',
  metadata_only: 'metadata only',
  skipped: 'skipped',
  failed: 'failed',
  given_up: 'given up',
  pruned: 'removed',
};

/** "12 indexed · 2 failed": the counts that are not zero, in the words a person uses. */
export function summaryText(summary: Record<string, number>): string {
  return Object.entries(summary)
    .filter(([key, count]) => count > 0 && key in SUMMARY_LABELS)
    .map(([key, count]) => `${count.toLocaleString('en-GB')} ${SUMMARY_LABELS[key]}`)
    .join(' · ');
}

/** What the cycle was, with how it ended: "Sync failed", "Rebuild finished". */
export function cycleTitle(cycle: ReconcileCycle): string {
  const ok = cycleOk(cycle);
  // The history leaves out the row of a rebuild still running, so one shown here has finished.
  if (cycle.kind === 'rebuild') return ok ? 'Index rebuilt' : 'Rebuild failed';
  if (cycle.kind === 'sweep') return ok ? 'Cleanup finished' : 'Cleanup failed';
  return ok ? 'Sync finished' : 'Sync failed';
}

/** "1 document", "2,412 documents". */
export function documentCount(count: number): string {
  return `${count.toLocaleString('en-GB')} ${count === 1 ? 'document' : 'documents'}`;
}

/** How far a sync has got: "340 of 2,412 documents", or "12 documents so far" while the total is unknown. */
export function progressText(done: number, total: number | null): string {
  return total !== null ? `${done.toLocaleString('en-GB')} of ${documentCount(total)}` : `${documentCount(done)} so far`;
}

/** The count with its noun read from the number: "1 document", "3 documents". */
function counted(count: string): string {
  return documentCount(Number(count.replace(/,/g, '')));
}

/** A worker's own line in plain words: no zero counts, no "document(s)", no "index:" prefixes. */
export function plainDetail(text: string): string {
  const line = text.trim();
  if (/^pruned 0 deleted document\(?s?\)?$/i.test(line)) return 'Nothing to remove';
  if (/^indexed 0 document\(s\)$/i.test(line)) return 'Nothing new to index';
  const pruned = /^pruned ([\d,]+) deleted document\(s\)$/i.exec(line);
  if (pruned !== null) return `Removed ${counted(pruned[1] ?? '0')}`;
  const running = /^(rebuilding index: |indexing )([\d,]+)(?: of ([\d,]+)| documents)$/i.exec(line);
  if (running !== null) {
    const rebuilding = running[1]?.startsWith('rebuilding') === true;
    const done = running[2] ?? '0';
    const total = running[3];
    const lead = rebuilding ? 'Rebuilding the index: ' : 'Indexing ';
    if (total === undefined) {
      if (done === '0') return rebuilding ? 'Rebuilding the index' : 'Checking for changes';
      return `${lead}${counted(done)}`;
    }
    if (done === '0') return rebuilding ? `${lead}${counted(total)} to read` : `Indexing ${counted(total)}`;
    return `${lead}${done} of ${counted(total)}`;
  }
  return line.replace(/(\d[\d,]*)(\s+(?:[a-z]+\s+)?)document\(s\)/gi, (_, count: string, between: string) =>
    `${count}${between}${count === '1' ? 'document' : 'documents'}`,
  );
}

/** "14 s", "3 min", "1 h 5 min", "4 h": the two largest units that are not zero. */
export function durationText(seconds: number): string {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = seconds % 60;
  return [
    hours > 0 ? `${hours} h` : '',
    minutes > 0 ? `${minutes} min` : '',
    hours === 0 && rest > 0 ? `${rest} s` : '',
  ]
    .filter((part) => part !== '')
    .join(' ');
}

/** Plain reasons for the failures the indexer records ("Type: message"), first match wins. */
const FAILURE_REASONS: ReadonlyArray<[RegExp, string]> = [
  [/embedding/i, "Couldn't be prepared for search"],
  [/timeout|timed out/i, 'Took too long and was stopped'],
  [/rate ?limit|\b429\b|quota|insufficient/i, 'The AI provider is limiting requests'],
  [/authentication|permission|\b40[13]\b/i, 'A service turned down the saved credentials'],
  [/connect|unreachable|network|transport|remoteprotocol/i, "A service it needs couldn't be reached"],
  [/\b5\d\d\b|server error|internalservererror/i, 'A service it needs returned an error'],
  // The indexer records an HTTP error from Paperless as "HTTPStatusError"; the AI providers' own
  // clients raise their own types ("NotFoundError: Error code: 404 - model not found").
  [/^HTTPStatusError\b.*(\b404\b|not found)/i, "Paperless couldn't find it"],
];

/** A plain reason for a recorded failure; the recorded text stays the detail behind it. */
export function failureReason(raw: string): string {
  return FAILURE_REASONS.find(([pattern]) => pattern.test(raw))?.[1] ?? "Couldn't be indexed";
}

/**
 * The sync that read the archive again after a rebuild. The indexer records the rebuild when it
 * clears the index; the next sync it records is the read, so that sync's end is the rebuild's.
 * Null when no such sync is recorded.
 */
export function rebuildRead(rebuild: ReconcileCycle, cycles: readonly ReconcileCycle[]): ReconcileCycle | null {
  return cycles
    .filter((cycle) => cycle.kind === 'sync' && cycle.id > rebuild.id)
    .reduce<ReconcileCycle | null>((first, cycle) => (first === null || cycle.id < first.id ? cycle : first), null);
}

/** What a cycle did, in words: its counts, else its own line. */
export function cycleDetail(cycle: ReconcileCycle): string {
  if (cycle.kind === 'rebuild' && cycleOk(cycle)) return 'The index was cleared and every document read again.';
  const counts = summaryText(cycle.summary);
  return counts !== '' ? counts : plainDetail(cycle.detail);
}

/** A rebuild is running and has not counted a document yet. */
export function rebuildStarting(status: IndexStatusResponse): boolean {
  return (status.rebuilding ?? null) !== null && (status.sync_progress?.done ?? 0) === 0;
}
