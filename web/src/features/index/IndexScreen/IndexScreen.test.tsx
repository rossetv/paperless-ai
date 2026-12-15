import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { StatsResponse } from '../../../api/types';
import type { FailedItem, IndexStatus } from '../indexApi';
import { IndexScreen } from './IndexScreen';

const mocks = vi.hoisted(() => ({
  role: 'admin' as string | null,
  status: {} as Record<string, unknown>,
  failed: {} as Record<string, unknown>,
  activity: {} as Record<string, unknown>,
  stats: {} as Record<string, unknown>,
  rebuild: vi.fn(),
  retry: vi.fn(),
  reconcile: vi.fn(),
}));

vi.mock('../../../hooks/useAuth', () => ({ useAuth: () => ({ role: mocks.role }) }));
vi.mock('../../../api/hooks', () => ({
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
vi.mock('../indexApi', () => ({
  useIndexLive: () => mocks.status,
  useFailedItems: () => mocks.failed,
  useRetryFailed: () => ({ isPending: false, mutate: mocks.retry }),
}));

const NOW = new Date().toISOString();

const STATUS: IndexStatus = {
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

const FAILED: FailedItem[] = [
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
    status?: Partial<IndexStatus>;
    failed?: FailedItem[];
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
    refetch: vi.fn(),
  };
  mocks.activity = { isError: false, data: { cycles: overrides.cycles ?? [] }, refetch: vi.fn() };
  mocks.stats = { data: STATS };
}

function view(): void {
  render(
    <MemoryRouter>
      <IndexScreen />
    </MemoryRouter>,
  );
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
    expect(screen.getByRole('navigation', { name: 'Admin sections' })).toBeInTheDocument();
  });

  it('gives a member the failed documents without the reason or any admin action', () => {
    load({ role: 'member', failed: [{ ...FAILED[0]!, last_error: null }] });
    view();
    expect(screen.getByText('Scanned receipt')).toBeInTheDocument();
    expect(screen.queryByText(/timed out/)).not.toBeInTheDocument();
    expect(screen.queryByText('No reason recorded.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retry all' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Rebuild the index/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'Admin sections' })).not.toBeInTheDocument();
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
      within(dialog).getByText(/all 2,412 documents are read and embedded again/),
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
