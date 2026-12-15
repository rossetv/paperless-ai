import type { ReconcileCycle } from '../../api/types';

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

/** A worker's own line with its "document(s)" read by the count before it: "indexed 1 document". */
export function plainDetail(text: string): string {
  return text.replace(/(\d[\d,]*)(\s+(?:[a-z]+\s+)?)document\(s\)/gi, (_, count: string, between: string) =>
    `${count}${between}${count === '1' ? 'document' : 'documents'}`,
  );
}

/**
 * When a rebuild ended. The indexer records the rebuild when it clears the index; the sync that
 * reads the archive again is the next one it records, so that sync's end is the rebuild's.
 * Falls back to the time the index was cleared when no such sync is recorded.
 */
export function rebuildFinishedAt(rebuild: ReconcileCycle, cycles: readonly ReconcileCycle[]): string {
  const next = cycles
    .filter((cycle) => cycle.kind === 'sync' && cycle.id > rebuild.id)
    .reduce<ReconcileCycle | null>((first, cycle) => (first === null || cycle.id < first.id ? cycle : first), null);
  return next === null ? rebuild.finished_at : next.finished_at;
}

/** What a cycle did, in words: its counts, else its own line. */
export function cycleDetail(cycle: ReconcileCycle): string {
  if (cycle.kind === 'rebuild' && cycleOk(cycle)) return 'The index was cleared and every document read again.';
  const counts = summaryText(cycle.summary);
  return counts !== '' ? counts : plainDetail(cycle.detail);
}
