import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { DaemonStatus, FailedDocument, IndexStatusResponse, StatsResponse } from '../../../api/types';
import { IndexScreen } from './IndexScreen';

const mocks = vi.hoisted(() => ({
  missing: [] as string[],
  role: 'admin' as string | null,
  status: {} as Record<string, unknown>,
  failed: {} as Record<string, unknown>,
  activity: {} as Record<string, unknown>,
  stats: {} as Record<string, unknown>,
  pollingBusy: false as boolean | undefined,
  rebuild: vi.fn(),
  retry: vi.fn(),
  reconcile: vi.fn(),
}));

vi.mock('../../../hooks/useAuth', () => ({ useAuth: () => ({ role: mocks.role }) }));
vi.mock('../../../api/hooks', () => ({
  useFailedDocuments: () => mocks.failed,
  useIndexActivity: () => mocks.activity,
  useStats: () => mocks.stats,
  useReconcile: () => ({ isPending: false, mutate: mocks.reconcile }),
  useRebuildIndex: () => ({
    isPending: false,
    isError: false,
    error: null,
    reset: vi.fn(),
    mutateAsync: mocks.rebuild,
  }),
}));
vi.mock('../../../api/readiness', () => ({
  useReadiness: () => ({ data: { ready: mocks.missing.length === 0, missing: mocks.missing, items: [] } }),
}));
vi.mock('../../../api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/client')>()),
  documentPdfUrl: (id: number) => `https://paperless-ai.example/base/api/documents/${id}/pdf`,
}));
vi.mock('../../../api/indexStatus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/indexStatus')>()),
  useIndexLive: (busy?: boolean) => {
    mocks.pollingBusy = busy;
    return mocks.status;
  },
  useRetryFailed: () => ({ isPending: false, mutate: mocks.retry }),
}));

const NOW = new Date().toISOString();

const STATUS: IndexStatusResponse = {
  health: 'ok',
  daemons: [
    {
      name: 'indexer',
      state: 'running',
      detail: 'syncing',
      processed_count: 10,
      last_heartbeat: NOW,
    },
    { name: 'search', state: 'idle', detail: 'serving', processed_count: 0, last_heartbeat: NOW },
  ],
};

const STATS: StatsResponse = {
  document_count: 2412,
  chunk_count: 31008,
  last_reconcile_at: '2026-12-15T09:41:00Z',
  embedding_model: 'text-embedding-3-small',
};

const FAILED: FailedDocument[] = [
  {
    document_id: 7,
    title: 'Scanned receipt',
    failure_count: 3,
    last_error: 'OCR timed out after 120 s',
    last_attempt_at: '2026-12-15T08:00:00Z',
  },
];

function load(
  overrides: {
    status?: Partial<IndexStatusResponse>;
    failed?: FailedDocument[];
    role?: string | null;
    cycles?: unknown[];
  } = {},
): void {
  mocks.role = overrides.role === undefined ? 'admin' : overrides.role;
  mocks.status = {
    isLoading: false,
    isError: false,
    data: { ...STATUS, ...overrides.status },
    refetch: vi.fn(),
  };
  mocks.failed = {
    isError: false,
    data: { documents: overrides.failed ?? FAILED },
    refetch: vi.fn().mockResolvedValue({ data: undefined }),
  };
  mocks.activity = { isError: false, data: { cycles: overrides.cycles ?? [] }, refetch: vi.fn() };
  mocks.stats = { data: STATS, refetch: vi.fn() };
  mocks.missing = [];
}

/** Renders the page; the returned function renders it again, as a fresh poll would. */
function view(): () => void {
  // A new element each time, or React skips the render.
  const ui = (): React.ReactElement => (
    <MemoryRouter>
      <IndexScreen />
    </MemoryRouter>
  );
  const { rerender } = render(ui());
  return () => rerender(ui());
}

const REBUILD_CYCLE = {
  kind: 'sync',
  started_at: '2026-12-15T09:00:00Z',
  finished_at: '2026-12-15T09:00:01Z',
  ok: true,
  summary: { rebuilt: 1 },
  detail: 'index rebuilt — re-indexing the whole archive',
};

async function requestRebuild(user = userEvent.setup()): Promise<void> {
  await user.click(screen.getByRole('button', { name: /Rebuild the index/ }));
  const dialog = await screen.findByRole('dialog');
  await user.type(within(dialog).getByLabelText(/Type REBUILD/), 'REBUILD');
  await user.click(within(dialog).getByRole('button', { name: 'Rebuild now' }));
  await screen.findByRole('button', { name: 'Rebuild running' });
}

beforeEach(() => {
  mocks.rebuild.mockReset().mockResolvedValue({ accepted: true, detail: '' });
  mocks.retry.mockReset();
  mocks.reconcile.mockReset();
});

describe('IndexScreen', () => {
  it('shows an admin the failure reason, the retry and the rebuild', () => {
    load();
    view();
    expect(screen.getByText('OCR timed out after 120 s')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry all' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Rebuild the index/ })).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: 'Settings sections' })).toBeInTheDocument();
  });

  it('offers Finish setup, and not the check or the rebuild, until setup is saved', async () => {
    load();
    mocks.missing = ['PAPERLESS_TOKEN'];
    view();
    expect(screen.queryByRole('button', { name: 'Check Paperless now' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Rebuild the index/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Finish setup' })).toBeInTheDocument();
  });

  it('says plainly why a document could not be indexed, keeping the recorded text below', () => {
    load({
      failed: [{ ...FAILED[0]!, last_error: 'EmbeddingError: Non-retryable embedding failure on batch 0 (1 texts)' }],
    });
    view();
    expect(screen.getByText("Couldn't be prepared for search")).toBeInTheDocument();
    expect(screen.getByText(/Non-retryable embedding failure/)).toBeInTheDocument();
  });

  it('reads the stats again when the history shows a new cycle, so Last sync follows it', () => {
    load({ cycles: [{ ...REBUILD_CYCLE, id: 4 }] });
    const rerender = view();
    expect(mocks.stats['refetch']).not.toHaveBeenCalled();
    mocks.activity = { isError: false, data: { cycles: [{ ...REBUILD_CYCLE, id: 5 }] }, refetch: vi.fn() };
    rerender();
    expect(mocks.stats['refetch']).toHaveBeenCalledTimes(1);
    rerender();
    expect(mocks.stats['refetch']).toHaveBeenCalledTimes(1);
  });

  it('reads the stats again as soon as the status shows a sync has ended, before the history does', () => {
    load({ status: { sync_progress: { done: 3, total: 9 } } });
    const rerender = view();
    expect(mocks.stats['refetch']).not.toHaveBeenCalled();
    mocks.status = { ...mocks.status, data: { ...STATUS, sync_progress: null } };
    rerender();
    expect(mocks.stats['refetch']).toHaveBeenCalledTimes(1);
    rerender();
    expect(mocks.stats['refetch']).toHaveBeenCalledTimes(1);
  });

  it('opens a failed document\'s PDF through the API base URL', () => {
    load();
    view();
    expect(screen.getByRole('link', { name: /View PDF of document 7/ })).toHaveAttribute(
      'href',
      'https://paperless-ai.example/base/api/documents/7/pdf',
    );
  });

  it('gives a member the failed documents without the reason or any admin action', () => {
    load({ role: 'member', failed: [{ ...FAILED[0]!, last_error: null }] });
    view();
    expect(screen.getByText('Scanned receipt')).toBeInTheDocument();
    expect(screen.queryByText(/timed out/)).not.toBeInTheDocument();
    expect(screen.queryByText('No reason recorded.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retry all' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Rebuild the index/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'Settings sections' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Check Paperless now' })).toBeInTheDocument();
  });

  it('gives a read-only person no buttons at all', () => {
    load({ role: 'readonly' });
    view();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('asks for a retry of the failed documents', async () => {
    load();
    view();
    await userEvent.click(screen.getByRole('button', { name: 'Retry all' }));
    expect(mocks.retry).toHaveBeenCalledOnce();
  });

  it('shows how far a sync has got, with the indexer heartbeat', () => {
    load({ status: { sync_progress: { done: 340, total: 2412 } } });
    view();
    const bar = screen.getByRole('progressbar', { name: 'Syncing documents' });
    expect(bar).toHaveAttribute('aria-valuenow', '340');
    expect(bar).toHaveAttribute('aria-valuemax', '2412');
    expect(screen.getByText('340 of 2,412 documents')).toBeInTheDocument();
    expect(screen.getByText(/Indexer is working\. Last heartbeat/)).toBeInTheDocument();
  });

  it('counts documents so far while the total is not known', () => {
    load({ status: { sync_progress: { done: 12, total: null } } });
    view();
    expect(screen.getByText('12 documents so far')).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).not.toHaveAttribute('aria-valuenow');
  });

  it('says the indexer has gone quiet when it has stopped mid-run', () => {
    load({
      status: {
        sync_progress: { done: 1, total: 5 },
        daemons: [
          {
            name: 'indexer',
            state: 'stopped',
            detail: '',
            processed_count: 0,
            last_heartbeat: '2026-12-15T08:00:00Z',
          },
        ],
      },
    });
    view();
    expect(screen.getByText(/The indexer has gone quiet/)).toBeInTheDocument();
  });

  it('shows the rebuilding state and blocks a second rebuild', () => {
    load({ status: { rebuilding: '2026-12-15T09:00:00Z' } });
    view();
    expect(screen.getByRole('heading', { name: 'Rebuilding the index' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Rebuild running' })).toBeDisabled();
  });

  it('makes the Paperless check wait while a rebuild runs', () => {
    load({ status: { rebuilding: '2026-12-15T09:00:00Z' } });
    view();
    expect(screen.queryByRole('button', { name: 'Check Paperless now' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Check after the rebuild' })).toBeDisabled();
  });

  it('says Starting, with an empty bar and no zero counts, until a rebuild has counted a document', () => {
    load({ status: { rebuilding: '2026-12-15T09:00:00Z', sync_progress: { done: 0, total: 2412 } } });
    view();
    const bar = screen.getByRole('progressbar', { name: 'Rebuilding the index' });
    expect(bar).not.toHaveAttribute('aria-valuenow');
    expect(within(bar.parentElement as HTMLElement).getByText('Starting')).toBeInTheDocument();
    expect(screen.queryByText(/0 documents so far|0 of/)).not.toBeInTheDocument();
    expect(screen.queryByText(/passages/)).not.toBeInTheDocument();
  });

  it('says Starting once on the rebuild screen, and the history row agrees with the card', () => {
    load({ status: { rebuilding: '2026-12-15T09:00:00Z', sync_progress: { done: 0, total: 2412 } } });
    view();
    expect(screen.getAllByText('Starting')).toHaveLength(1);
    expect(screen.getByText('Counting…')).toBeInTheDocument();
    expect(screen.getByText('Getting ready')).toBeInTheDocument();
  });

  it('counts a rebuild once it has read a document', () => {
    load({ status: { rebuilding: '2026-12-15T09:00:00Z', sync_progress: { done: 5, total: 2412 } } });
    view();
    expect(screen.getAllByText('5 of 2,412 documents').length).toBeGreaterThan(0);
  });

  it('shows the rebuild button calm, not as a danger, while a rebuild runs', () => {
    load({ status: { rebuilding: '2026-12-15T09:00:00Z' } });
    view();
    expect(screen.getByRole('button', { name: 'Rebuild running' }).className).not.toMatch(/destructive/);
  });

  it('lists the running rebuild once, at the top of the history, with how far it has got', () => {
    load({
      status: { rebuilding: '2026-12-15T09:00:00Z', sync_progress: { done: 1, total: null } },
      cycles: [
        { id: 3, ...REBUILD_CYCLE, kind: 'rebuild' },
        { id: 2, ...REBUILD_CYCLE, kind: 'rebuild', started_at: '2026-12-01T09:00:00Z', finished_at: '2026-12-01T09:00:01Z' },
      ],
    });
    view();
    const rows = within(screen.getByRole('region', { name: 'Sync history' })).getAllByRole('listitem');
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('Rebuild running');
    expect(rows[0]).toHaveTextContent('1 document so far');
    expect(rows[1]).toHaveTextContent('Index rebuilt');
  });

  it('says why the failed list is empty while a rebuild runs, when the history still counts failures', () => {
    load({
      status: { rebuilding: '2026-12-15T09:00:00Z' },
      failed: [],
      cycles: [{ id: 2, kind: 'sync', started_at: '2026-12-15T08:00:00Z', finished_at: '2026-12-15T08:00:01Z', ok: true, summary: { indexed: 3, failed: 1 }, detail: '' }],
    });
    view();
    expect(within(screen.getByRole('region', { name: /^Failed documents/ })).getByText(/starts again with the rebuild/)).toBeInTheDocument();
  });

  it('shows workers waiting for setup as waiting, without the names of the settings they lack', () => {
    const detail = 'waiting for configuration: PAPERLESS_TOKEN, OPENAI_API_KEY';
    load({
      status: {
        daemons: [
          { name: 'indexer', state: 'running', detail, processed_count: 0, last_heartbeat: NOW },
          { name: 'search', state: 'running', detail: 'waiting for configuration; search answers 503 until it is saved', processed_count: 0, last_heartbeat: NOW },
        ],
      },
    });
    view();
    const workers = within(screen.getByRole('region', { name: 'Workers' }));
    expect(workers.getAllByText('Waiting for setup')).toHaveLength(2);
    expect(workers.queryByText('Working')).not.toBeInTheDocument();
    expect(screen.queryByText(/PAPERLESS_TOKEN|503/)).not.toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: 'Index' })).getByText('Waiting for setup')).toBeInTheDocument();
  });

  it('polls quickly once a rebuild is asked for, so a short one is not missed', async () => {
    load();
    view();
    expect(mocks.pollingBusy).toBeFalsy();
    await requestRebuild();
    expect(mocks.pollingBusy).toBe(true);
  });

  it('frees the rebuild once the history shows a rebuild newer than the request', async () => {
    load({ cycles: [{ ...REBUILD_CYCLE, id: 4 }] });
    const refresh = view();
    await requestRebuild();

    // The rebuild that was already there before the request does not count.
    refresh();
    expect(screen.getByRole('button', { name: 'Rebuild running' })).toBeDisabled();

    mocks.activity = { isError: false, data: { cycles: [{ ...REBUILD_CYCLE, id: 5 }, { ...REBUILD_CYCLE, id: 4 }] } };
    refresh();
    expect(screen.getByRole('button', { name: /Rebuild the index/ })).toBeEnabled();
  });

  it('does not free the rebuild on an older rebuild when the history had not loaded at the request', async () => {
    load();
    mocks.activity = { isError: true, data: undefined, refetch: vi.fn() };
    const refresh = view();
    await requestRebuild();

    // The history loads late, holding a rebuild from before the request.
    mocks.activity = { isError: false, data: { cycles: [{ ...REBUILD_CYCLE, id: 4 }] } };
    refresh();
    expect(screen.getByRole('button', { name: 'Rebuild running' })).toBeDisabled();
  });

  it('frees the rebuild after a while even when no poll ever saw it', async () => {
    // Testing Library's waits never fire under Vitest's fake timers, so this one drives events by hand.
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    try {
      load();
      view();
      fireEvent.click(screen.getByRole('button', { name: /Rebuild the index/ }));
      const dialog = screen.getByRole('dialog');
      fireEvent.change(within(dialog).getByLabelText(/Type REBUILD/), { target: { value: 'REBUILD' } });
      await act(async () => {
        fireEvent.click(within(dialog).getByRole('button', { name: 'Rebuild now' }));
      });
      expect(screen.getByRole('button', { name: 'Rebuild running' })).toBeDisabled();
      act(() => vi.advanceTimersByTime(3 * 60_000));
      expect(screen.getByRole('button', { name: /Rebuild the index/ })).toBeEnabled();
    } finally {
      vi.useRealTimers();
    }
  });

  describe('Check Paperless now', () => {
    function start(cycles: unknown[] = [{ ...REBUILD_CYCLE, id: 5, summary: {} }], atPress?: number[]): () => void {
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] });
      load({ cycles });
      // The list read when the button is pressed, which may differ from what the page held.
      if (atPress !== undefined) {
        const documents = atPress.map((id) => ({ ...FAILED[0]!, document_id: id }));
        mocks.failed['refetch'] = vi.fn().mockResolvedValue({ isSuccess: true, data: { documents } });
      }
      mocks.reconcile.mockImplementation((_arg: unknown, options: { onSuccess: () => void }) => options.onSuccess());
      const refresh = view();
      fireEvent.click(screen.getByRole('button', { name: 'Check Paperless now' }));
      expect(screen.getByRole('button', { name: 'Checking…' })).toBeDisabled();
      return refresh;
    }

    afterEach(() => vi.useRealTimers());

    it('stays busy until a newer cycle appears, then says what it found', async () => {
      const refresh = start();
      act(() => vi.advanceTimersByTime(30_000));
      expect(screen.getByRole('button', { name: 'Checking…' })).toBeDisabled();
      mocks.activity = {
        isError: false,
        // The cleanup after the sync is newer, and is not the answer.
        data: { cycles: [{ ...REBUILD_CYCLE, id: 7, kind: 'sweep', summary: { pruned: 0 } }, { ...REBUILD_CYCLE, id: 6, summary: { indexed: 2 }, detail: 'indexed 2, 0 failed' }, { ...REBUILD_CYCLE, id: 5 }] },
        refetch: vi.fn(),
      };
      await act(async () => refresh());
      expect(screen.getByRole('button', { name: 'Check Paperless now' })).toBeEnabled();
      expect(screen.getByText('Checked Paperless: 2 documents indexed.')).toBeInTheDocument();
    });

    it('says Paperless is still not answering when the same outage row is moved on by the check', async () => {
      const outage = { ...REBUILD_CYCLE, id: 6, ok: false, summary: {}, detail: 'retrying after error: Paperless is not answering', finished_at: '2026-12-15T09:00:00Z' };
      const refresh = start([outage]);
      act(() => vi.advanceTimersByTime(5_000));
      expect(screen.getByRole('button', { name: 'Checking…' })).toBeDisabled();
      mocks.activity = { isError: false, data: { cycles: [{ ...outage, finished_at: '2026-12-15T09:05:00Z' }] }, refetch: vi.fn() };
      await act(async () => refresh());
      expect(screen.getByText('Paperless is still not answering.')).toBeInTheDocument();
    });

    /** Finishes the check with a sync that failed `failed` documents, the failed list then holding `after`. */
    async function finish(failed: number, after: number[], atPress: number[] = [7]): Promise<void> {
      const refresh = start([{ ...REBUILD_CYCLE, id: 5, ok: false, summary: { indexed: 0, failed: 1 } }], atPress);
      const documents = after.map((id) => ({ ...FAILED[0]!, document_id: id }));
      mocks.failed = { isError: false, data: { documents: FAILED }, refetch: vi.fn().mockResolvedValue({ isSuccess: true, data: { documents } }) };
      mocks.activity = {
        isError: false,
        data: { cycles: [{ ...REBUILD_CYCLE, id: 6, ok: false, summary: { indexed: 0, failed }, detail: 'Index cycle failed' }, { ...REBUILD_CYCLE, id: 5 }] },
        refetch: vi.fn(),
      };
      await act(async () => refresh());
    }

    it('says a document that failed before still could not be indexed', async () => {
      await finish(1, [7]);
      expect(screen.getByText('Checked Paperless: 1 document still couldn’t be indexed.')).toBeInTheDocument();
    });

    it('takes the earlier failures from a read made when the button is pressed, not from a stale list', async () => {
      // The page held [7]; by the press a background cycle had failed 9 as well.
      await finish(2, [7, 9], [7, 9]);
      expect(screen.getByText('Checked Paperless: 2 documents still couldn’t be indexed.')).toBeInTheDocument();
    });

    it('calls a different failed document new, though the count is the same', async () => {
      await finish(1, [9]);
      expect(screen.getByText('Checked Paperless: 1 new document couldn’t be indexed.')).toBeInTheDocument();
    });

    it('gives no old-or-new verdict when the failed list cannot be read after the check', async () => {
      const refresh = start([{ ...REBUILD_CYCLE, id: 5, ok: false, summary: { indexed: 0, failed: 1 } }]);
      // A failed read resolves with the last good list still in `data`, as the query library does.
      const stale = { isError: true, isSuccess: false, data: { documents: [FAILED[0]!] } };
      mocks.failed = { isError: false, data: { documents: FAILED }, refetch: vi.fn().mockResolvedValue(stale) };
      mocks.activity = {
        isError: false,
        data: { cycles: [{ ...REBUILD_CYCLE, id: 6, ok: false, summary: { indexed: 0, failed: 1 }, detail: 'Index cycle failed' }, { ...REBUILD_CYCLE, id: 5 }] },
        refetch: vi.fn(),
      };
      await act(async () => refresh());
      expect(screen.getByText('Checked Paperless: 1 document couldn’t be indexed.')).toBeInTheDocument();
    });

    it('drops the answer of a check that a newer check has replaced', async () => {
      const refresh = start();
      let answerFirst: (value: unknown) => void = () => undefined;
      const slow = new Promise((resolve) => {
        answerFirst = resolve;
      });
      mocks.failed = { isError: false, data: { documents: [] }, refetch: vi.fn().mockReturnValue(slow) };
      mocks.activity = {
        isError: false,
        data: { cycles: [{ ...REBUILD_CYCLE, id: 6, summary: { indexed: 2 }, detail: 'indexed 2, 0 failed' }, { ...REBUILD_CYCLE, id: 5 }] },
        refetch: vi.fn(),
      };
      await act(async () => refresh());
      fireEvent.click(screen.getByRole('button', { name: 'Check Paperless now' }));
      expect(screen.getByRole('button', { name: 'Checking…' })).toBeDisabled();
      await act(async () => answerFirst({ isSuccess: true, data: { documents: [] } }));
      expect(screen.queryByText(/Checked Paperless/)).not.toBeInTheDocument();
    });

    it('says how many of the failures are new when some are old', async () => {
      await finish(2, [7, 9]);
      expect(screen.getByText('Checked Paperless: 2 documents couldn’t be indexed, 1 of them new.')).toBeInTheDocument();
    });

    it('says the check is still running, with no verdict, when no cycle comes in time', () => {
      start();
      act(() => vi.advanceTimersByTime(61_000));
      expect(screen.getByRole('button', { name: 'Check Paperless now' })).toBeEnabled();
      expect(screen.getByText(/still being checked/)).toBeInTheDocument();
      expect(screen.queryByText(/answering/)).not.toBeInTheDocument();
    });
  });

  it('says in words that a worker is retrying or paused, and keeps the server\'s detail line', () => {
    load({
      status: {
        daemons: [
          { name: 'ocr', state: 'running', detail: 'Provider unavailable', processed_count: 1, last_heartbeat: NOW, waiting: 'retrying' },
          { name: 'classifier', state: 'idle', detail: 'Waiting for setup', processed_count: 0, last_heartbeat: NOW, waiting: 'paused' },
        ],
      },
    });
    view();
    expect(screen.getByText('Retrying')).toBeInTheDocument();
    expect(screen.getByText('Paused')).toBeInTheDocument();
    expect(screen.getByText(/Provider unavailable/)).toBeInTheDocument();
  });

  it.each([
    ['Paperless', 'retrying after error: Paperless is not answering', 'Waiting for Paperless'],
    ['the AI provider', 'Retrying: the AI provider is not answering', 'Waiting for the AI provider'],
    ['an unknown cause', 'Retrying after an error', 'Retrying after an error'],
  ])('says the index is waiting, not working, while every worker waits on %s', (_cause, detail, text) => {
    const daemon = (name: string): DaemonStatus => ({ name, state: 'running', detail, processed_count: 1, last_heartbeat: NOW, waiting: 'retrying' });
    load({ status: { health: 'degraded', daemons: [daemon('ocr'), daemon('classifier'), daemon('indexer')] } });
    view();
    const index = within(screen.getByRole('region', { name: 'Index' }));
    expect(index.getByText(text)).toBeInTheDocument();
    expect(index.queryByText('Working')).not.toBeInTheDocument();
  });

  it('reads a status with no waiting field as before', () => {
    load();
    view();
    expect(screen.queryByText('Retrying')).not.toBeInTheDocument();
    expect(screen.getByText(/^syncing · Heartbeat/)).toBeInTheDocument();
  });

  it('names every worker state the same way, a capitalised word, with the detail below it', () => {
    load({
      status: {
        daemons: [
          { name: 'classifier', state: 'idle', detail: 'idle', processed_count: 0, last_heartbeat: NOW },
          { name: 'indexer', state: 'running', detail: 'indexed 3 document(s)', processed_count: 3, last_heartbeat: NOW },
        ],
      },
    });
    view();
    const workers = within(screen.getByRole('region', { name: 'Workers' }));
    expect(workers.getByText('Idle')).toBeInTheDocument();
    expect(workers.getByText('Working')).toBeInTheDocument();
    expect(workers.queryByText('idle')).not.toBeInTheDocument();
    expect(workers.getByText(/^indexed 3 documents · Heartbeat/)).toBeInTheDocument();
  });

  it('shows a worker that has never reported as not started, not stopped, and keeps the index working', () => {
    load({
      status: {
        health: 'degraded',
        daemons: [
          { name: 'ocr', state: 'stopped', detail: 'no heartbeat recorded', processed_count: 0, last_heartbeat: '1970-01-01T00:00:00+00:00' },
          { name: 'indexer', state: 'idle', detail: 'idle', processed_count: 0, last_heartbeat: NOW },
          { name: 'search', state: 'running', detail: 'serving search requests', processed_count: 0, last_heartbeat: NOW },
        ],
      },
    });
    view();
    const workers = within(screen.getByRole('region', { name: 'Workers' }));
    expect(workers.getByText('Not started')).toBeInTheDocument();
    expect(workers.queryByText('Stopped')).not.toBeInTheDocument();
    expect(workers.getByText('No heartbeat yet')).toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: 'Index' })).getByText('Working')).toBeInTheDocument();
  });

  it('says the index is starting, not working, while no pipeline worker has reported', () => {
    const never = '1970-01-01T00:00:00+00:00';
    load({
      status: {
        health: 'ok',
        daemons: [
          ...['ocr', 'classifier', 'indexer'].map((name) => ({
            name, state: 'running' as const, detail: '', processed_count: 0, last_heartbeat: never,
          })),
          // The search server always reports, so it cannot be what ends "Starting".
          { name: 'search', state: 'running', detail: 'serving search requests', processed_count: 0, last_heartbeat: NOW },
        ],
      },
    });
    view();
    const index = within(screen.getByRole('region', { name: 'Index' }));
    expect(index.getByText('Starting')).toBeInTheDocument();
    expect(index.queryByText('Working')).not.toBeInTheDocument();
  });

  it('shows nothing about progress when nothing is running', () => {
    load();
    view();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  });

  it('wipes nothing until the confirm is typed, and says what the rebuild costs', async () => {
    load();
    view();
    await userEvent.click(screen.getByRole('button', { name: /Rebuild the index/ }));
    const dialog = await screen.findByRole('dialog');
    expect(
      within(dialog).getByText(/all 2,412 documents are read and indexed again/),
    ).toBeInTheDocument();
    const go = within(dialog).getByRole('button', { name: 'Rebuild now' });
    expect(go).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText(/Type REBUILD/), 'REBUILD');
    expect(go).toBeEnabled();
    await userEvent.click(go);
    expect(mocks.rebuild).toHaveBeenCalledOnce();
  });

  it('shows a sync where every document failed as not ok', () => {
    load({
      cycles: [
        {
          id: 1,
          kind: 'sync',
          started_at: '2026-12-15T09:00:00Z',
          finished_at: '2026-12-15T09:00:03Z',
          ok: true,
          summary: { indexed: 0, failed: 4 },
          detail: 'indexed 0, 4 failed',
        },
      ],
    });
    view();
    expect(screen.getByText('Sync failed')).toBeInTheDocument();
  });

  it('shows an error with a retry when the status cannot be loaded', () => {
    load();
    mocks.status = {
      isLoading: false,
      isError: true,
      data: undefined,
      isFetching: false,
      refetch: vi.fn(),
    };
    view();
    expect(screen.getByRole('alert')).toHaveTextContent('Could not load the index.');
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
  });

  it('collapses a long list of failures behind a Show all', async () => {
    const many = Array.from({ length: 25 }, (_, i) => ({
      ...FAILED[0]!,
      document_id: i + 1,
      title: `Doc ${i + 1}`,
    }));
    load({ failed: many });
    view();
    expect(screen.queryByText('Doc 25')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Show all 25' }));
    expect(screen.getByText('Doc 25')).toBeInTheDocument();
  });
});
