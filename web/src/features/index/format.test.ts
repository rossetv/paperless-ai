import type { ReconcileCycle } from '../../api/types';
import { cycleDetail, cycleOk, cycleTitle, durationText, failureReason, rebuildRead, heartbeatAge, plainDetail, progressText, summaryText } from './format';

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
    expect(cycleDetail(cycle({ kind: 'sweep', detail: 'pruned 0 deleted document(s)' }))).toBe('Nothing to remove');
  });
});

describe('plainDetail', () => {
  it('reads "document(s)" as one or many from the count before it', () => {
    expect(plainDetail('processing 1 document(s)')).toBe('processing 1 document');
    expect(plainDetail('indexed 1,204 document(s)')).toBe('indexed 1,204 documents');
  });
});

describe('plainDetail wording', () => {
  it('says nothing was removed or added instead of counting zero', () => {
    expect(plainDetail('pruned 0 deleted document(s)')).toBe('Nothing to remove');
    expect(plainDetail('pruned 3 deleted document(s)')).toBe('Removed 3 documents');
    expect(plainDetail('indexed 0 document(s)')).toBe('Nothing new to index');
  });

  it('reads a running count as a sentence, with no "0 of"', () => {
    expect(plainDetail('rebuilding index: 0 of 623')).toBe('Rebuilding the index: 623 documents to read');
    expect(plainDetail('rebuilding index: 12 of 623')).toBe('Rebuilding the index: 12 of 623 documents');
    expect(plainDetail('indexing 340 of 2,412')).toBe('Indexing 340 of 2,412 documents');
    expect(plainDetail('indexing 1 documents')).toBe('Indexing 1 document');
  });

  it('counts nothing while no document is done and the total is not known', () => {
    expect(plainDetail('rebuilding index: 0 documents')).toBe('Rebuilding the index');
    expect(plainDetail('indexing 0 documents')).toBe('Checking for changes');
  });
});

describe('durationText', () => {
  it('uses the two largest units that are not zero', () => {
    expect(durationText(14)).toBe('14 s');
    expect(durationText(180)).toBe('3 min');
    expect(durationText(3900)).toBe('1 h 5 min');
    expect(durationText(14_400)).toBe('4 h');
    expect(durationText(65)).toBe('1 min 5 s');
  });
});

describe('failureReason', () => {
  it('gives each kind of failure the indexer records a plain reason', () => {
    expect(failureReason('EmbeddingError: Non-retryable embedding failure on batch 0 (1 texts)')).toBe(
      "Couldn't be prepared for search",
    );
    expect(failureReason('ReadTimeout: timed out')).toBe('Took too long and was stopped');
    expect(failureReason('OCR timed out after 120 s')).toBe('Took too long and was stopped');
    expect(failureReason('ConnectError: [Errno 111] Connection refused')).toBe(
      "A service it needs couldn't be reached",
    );
    expect(failureReason('RateLimitError: Error code: 429')).toBe('The AI provider is limiting requests');
    expect(failureReason("HTTPStatusError: Client error '401 Unauthorized' for url 'x'")).toBe(
      'A service turned down the saved credentials',
    );
    expect(failureReason("HTTPStatusError: Server error '502 Bad Gateway' for url 'x'")).toBe(
      'A service it needs returned an error',
    );
    expect(failureReason("HTTPStatusError: Client error '404 Not Found' for url 'x'")).toBe(
      "Paperless couldn't find it",
    );
    expect(failureReason("NotFoundError: Error code: 404 - {'error': {'message': 'The model does not exist'}}")).toBe(
      "Couldn't be indexed",
    );
    expect(failureReason('NotFoundError: model not found')).toBe("Couldn't be indexed");
    expect(failureReason('ValueError: cannot read page 3')).toBe("Couldn't be indexed");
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

describe('rebuildRead', () => {
  const wipe = cycle({ id: 5, kind: 'rebuild', started_at: '2026-12-15T09:00:00Z', finished_at: '2026-12-15T09:00:01Z', summary: { rebuilt: 1 } });
  const read = cycle({ id: 6, started_at: '2026-12-15T09:00:02Z', finished_at: '2026-12-15T09:40:00Z' });

  it('finds the first sync after the rebuild, not a later one', () => {
    const later = cycle({ id: 7, started_at: '2026-12-15T10:00:00Z', finished_at: '2026-12-15T10:00:05Z' });
    expect(rebuildRead(wipe, [later, read, wipe])).toBe(read);
  });

  it('finds none when the only sync is from before the rebuild', () => {
    const before = cycle({ id: 4, finished_at: '2026-12-15T08:00:00Z' });
    expect(rebuildRead(wipe, [wipe, before])).toBeNull();
  });
});
