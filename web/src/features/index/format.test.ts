import type { ReconcileCycle } from '../../api/types';
import { cycleOk, cycleTitle, heartbeatAge, summaryText } from './format';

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
  it('names a rebuild apart from a sync', () => {
    expect(cycleTitle(cycle({ kind: 'rebuild' }))).toBe('Rebuild finished');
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
