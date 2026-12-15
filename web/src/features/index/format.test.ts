import type { ReconcileCycle } from '../../api/types';
import { cycleDetail, cycleOk, cycleTitle, rebuildFinishedAt, heartbeatAge, plainDetail, progressText, summaryText } from './format';

const NOON = new Date('2026-12-15T12:00:00Z');

function cycle(overrides: Partial<ReconcileCycle>): ReconcileCycle {
  return {
    id: 1,
    kind: 'sync',
    started_at: '2026-12-15T11:00:00Z',
    finished_at: '2026-12-15T11:00:06Z',
    ok: true,
    summary: {},
    detail: '',
    ...overrides,
  };
}

describe('cycleOk', () => {
  it('reads a sync where every document failed as not ok even when the server said ok', () => {
    expect(cycleOk(cycle({ summary: { indexed: 0, skipped: 0, failed: 4 } }))).toBe(false);
  });

  it('keeps a sync with some failures ok when other documents went through', () => {
    expect(cycleOk(cycle({ summary: { indexed: 3, failed: 1 } }))).toBe(true);
  });

  it('keeps a cycle the server recorded as not ok', () => {
    expect(cycleOk(cycle({ ok: false, summary: { indexed: 3 } }))).toBe(false);
  });

  it('does not apply the failed-count rule to a sweep', () => {
    expect(cycleOk(cycle({ kind: 'sweep', summary: { failed: 2 } }))).toBe(true);
  });
});

describe('cycleTitle', () => {
  it('names a finished rebuild as done, apart from a sync', () => {
    expect(cycleTitle(cycle({ kind: 'rebuild' }))).toBe('Index rebuilt');
    expect(cycleTitle(cycle({ summary: { failed: 2 } }))).toBe('Sync failed');
  });
});

describe('summaryText', () => {
  it('lists only counts above zero and leaves out keys it has no words for', () => {
    expect(summaryText({ indexed: 12, failed: 0, skipped: 2, aborted: 1 })).toBe(
      '12 indexed · 2 skipped',
    );
  });
});

describe('cycleDetail', () => {
  it('says what a rebuild did instead of counting one rebuild', () => {
    const text = cycleDetail(cycle({ kind: 'rebuild', summary: { rebuilt: 1 }, detail: 'index rebuilt — re-indexing the whole archive' }));
    expect(text).not.toMatch(/1 rebuilt/);
    expect(text).toMatch(/every document read again/);
  });

  it('falls back to the worker line, with its plural read from the count', () => {
    expect(cycleDetail(cycle({ kind: 'sweep', detail: 'pruned 0 deleted document(s)' }))).toBe('pruned 0 deleted documents');
  });
});

describe('plainDetail', () => {
  it('reads "document(s)" as one or many from the count before it', () => {
    expect(plainDetail('processing 1 document(s)')).toBe('processing 1 document');
    expect(plainDetail('indexed 1,204 document(s)')).toBe('indexed 1,204 documents');
  });
});

describe('progressText', () => {
  it('says one document in the singular', () => {
    expect(progressText(1, null)).toBe('1 document so far');
    expect(progressText(0, 1)).toBe('0 of 1 document');
    expect(progressText(340, 2412)).toBe('340 of 2,412 documents');
  });
});

describe('heartbeatAge', () => {
  it('counts seconds, then minutes, then hours', () => {
    expect(heartbeatAge('2026-12-15T11:59:56Z', NOON)).toBe('4 s ago');
    expect(heartbeatAge('2026-12-15T11:57:00Z', NOON)).toBe('3 min ago');
    expect(heartbeatAge('2026-12-15T09:00:00Z', NOON)).toBe('3 h ago');
  });

  it('is empty for a value that is not a time', () => {
    expect(heartbeatAge('never', NOON)).toBe('');
  });
});

describe('rebuildFinishedAt', () => {
  const wipe = cycle({ id: 5, kind: 'rebuild', started_at: '2026-12-15T09:00:00Z', finished_at: '2026-12-15T09:00:01Z', summary: { rebuilt: 1 } });
  const read = cycle({ id: 6, started_at: '2026-12-15T09:00:02Z', finished_at: '2026-12-15T09:40:00Z' });

  it('ends a rebuild when the sync that read the archive again ended, not when the index was cleared', () => {
    expect(rebuildFinishedAt(wipe, [read, wipe])).toBe('2026-12-15T09:40:00Z');
  });

  it('ignores a sync from before the rebuild and falls back to the time the index was cleared', () => {
    const before = cycle({ id: 4, finished_at: '2026-12-15T08:00:00Z' });
    expect(rebuildFinishedAt(wipe, [wipe, before])).toBe('2026-12-15T09:00:01Z');
  });
});
