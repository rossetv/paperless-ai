import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';

let status: { rebuilding: string | null; sync_progress: { done: number; total: number | null } | null } | undefined;
let lastReconcile: string | null = null;

vi.mock('../../api/hooks', () => ({ useIndexStatus: () => ({ data: status }) }));
vi.mock('../../api/client', () => ({
  getStats: vi.fn(() => Promise.resolve({ document_count: 5, last_reconcile_at: lastReconcile })),
}));

import { useRetryWhenIndexReady } from './useRetryWhenIndexReady';

function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  status = { rebuilding: null, sync_progress: { done: 1, total: 10 } };
  lastReconcile = null;
});

describe('useRetryWhenIndexReady', () => {
  it('does not retry while the first sync is still running', async () => {
    const retry = vi.fn();
    renderHook(() => useRetryWhenIndexReady(true, retry, 'q'), { wrapper });
    await new Promise((r) => setTimeout(r, 20));
    expect(retry).not.toHaveBeenCalled();
  });

  it('retries once when the sync has finished and the index has a finished sync on record', async () => {
    const retry = vi.fn();
    const { rerender } = renderHook(() => useRetryWhenIndexReady(true, retry, 'q'), { wrapper });
    status = { rebuilding: null, sync_progress: null };
    lastReconcile = '2026-12-15T10:00:00Z';
    rerender();
    await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
    rerender();
    await new Promise((r) => setTimeout(r, 20));
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it('stays quiet when nothing is waiting for the index', async () => {
    const retry = vi.fn();
    status = { rebuilding: null, sync_progress: null };
    lastReconcile = '2026-12-15T10:00:00Z';
    renderHook(() => useRetryWhenIndexReady(false, retry, 'q'), { wrapper });
    await new Promise((r) => setTimeout(r, 20));
    expect(retry).not.toHaveBeenCalled();
  });

  it('retries a question once even when its retry fails and the turn waits again', async () => {
    const retry = vi.fn();
    status = { rebuilding: null, sync_progress: null };
    lastReconcile = '2026-12-15T10:00:00Z';
    let waiting = true;
    const { rerender } = renderHook(() => useRetryWhenIndexReady(waiting, retry, 'q'), { wrapper });
    await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
    // The retry runs (no longer waiting), then fails with the same error.
    waiting = false;
    rerender();
    waiting = true;
    rerender();
    await new Promise((r) => setTimeout(r, 20));
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it('retries a new question again', async () => {
    const retry = vi.fn();
    status = { rebuilding: null, sync_progress: null };
    lastReconcile = '2026-12-15T10:00:00Z';
    let question = 'first';
    const { rerender } = renderHook(() => useRetryWhenIndexReady(true, retry, question), { wrapper });
    await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
    question = 'second';
    rerender();
    await waitFor(() => expect(retry).toHaveBeenCalledTimes(2));
  });
});
