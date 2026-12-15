import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import type { Readiness } from '../../../api/readiness';
import { IndexNotReadyScreen } from './IndexNotReadyScreen';

const mocks = vi.hoisted(() => ({
  role: 'admin' as string,
  readiness: undefined as Readiness | undefined,
  healthz: vi.fn(),
}));

vi.mock('../../../api/hooks', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/hooks')>()),
  useMe: () => ({ data: { user: { role: mocks.role } } }),
}));
vi.mock('../../../api/readiness', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/readiness')>()),
  useReadiness: ({ enabled = true }: { enabled?: boolean } = {}) => ({ data: enabled ? mocks.readiness : undefined }),
}));
vi.mock('../../../api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/client')>()),
  getHealthz: mocks.healthz,
}));

const SET_UP: Readiness = { ready: false, missing: [], items: [{ key: 'index_built', ok: false, message: '' }] };
const NOTHING_CONNECTED: Readiness = {
  ready: false,
  missing: ['PAPERLESS_TOKEN', 'OPENAI_API_KEY'],
  items: [{ key: 'paperless_token', ok: false, message: '' }],
};

function renderScreen(onRetry: () => void = () => {}, subject?: 'library'): void {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Routes>
          <Route path="/" element={<IndexNotReadyScreen onRetry={onRetry} {...(subject && { subject })} />} />
          <Route path="/setup" element={<p>The setup wizard</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  mocks.role = 'admin';
  mocks.readiness = SET_UP;
  mocks.healthz.mockReset().mockRejectedValue(new Error('503'));
});

describe('IndexNotReadyScreen', () => {
  it('explains the first read of the archive once setup is done', () => {
    renderScreen();
    expect(screen.getByText(/the index is initialising/i)).toBeInTheDocument();
    expect(screen.getByText(/indexed for the first time/i)).toBeInTheDocument();
  });

  it('speaks of the library, not search, when the library is waiting', () => {
    renderScreen(() => {}, 'library');
    expect(screen.getByText(/they appear here once that finishes/i)).toBeInTheDocument();
    expect(screen.queryByText(/search is ready/i)).not.toBeInTheDocument();
  });

  it('fires onRetry when "Retry now" is clicked', async () => {
    const onRetry = vi.fn();
    renderScreen(onRetry);
    await userEvent.click(screen.getByRole('button', { name: /retry now/i }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('tells an admin that setup is not finished, with the way back to it, when nothing is connected', async () => {
    mocks.readiness = NOTHING_CONNECTED;
    renderScreen();
    expect(screen.getByText("Setup isn't finished.")).toBeInTheDocument();
    expect(screen.queryByText(/initialising|few hours/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Finish setup' }));
    expect(screen.getByText('The setup wizard')).toBeInTheDocument();
  });

  it('tells a member that setup is not finished, without a way into it', async () => {
    mocks.role = 'member';
    mocks.healthz.mockResolvedValue({ status: 'unconfigured' });
    renderScreen();
    expect(await screen.findByText("Setup isn't finished.")).toBeInTheDocument();
    expect(screen.getByText(/an admin/i)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Finish setup' })).not.toBeInTheDocument();
  });
});
