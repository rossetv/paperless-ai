import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { queryKeys } from '../../api/hooks/keys';
import { SUGGESTIONS_KEY } from '../../api/ask';

let status: { rebuilding: string | null; sync_progress: { done: number; total: number | null } | null } | undefined;

vi.mock('../../api/hooks', () => ({ useIndexStatus: () => ({ data: status }) }));

import { useRefreshWhenIndexReady } from './useRefreshWhenIndexReady';

const BUILDING = { rebuilding: null, sync_progress: { done: 1, total: 10 } };
const READY = { rebuilding: null, sync_progress: null };

let client: QueryClient;
let statsCalls: number;
let suggestionCalls: number;

function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

/** The idle screen's two reads, which the server refuses with a 503 until the index can answer. */
function useReads() {
  useRefreshWhenIndexReady();
  const stats = useQuery({
    queryKey: queryKeys.stats(),
    queryFn: () => (++statsCalls === 1 ? Promise.reject(new Error('503')) : Promise.resolve({ n: 1 })),
    retry: false,
  });
  const suggestions = useQuery({
    queryKey: SUGGESTIONS_KEY,
    queryFn: () => (++suggestionCalls === 1 ? Promise.reject(new Error('503')) : Promise.resolve({ n: 1 })),
    retry: false,
  });
  return { stats, suggestions };
}

beforeEach(() => {
  client = new QueryClient();
  statsCalls = 0;
  suggestionCalls = 0;
  status = BUILDING;
});

describe('useRefreshWhenIndexReady', () => {
  it('fetches the stats and suggestions again when the first sync ends', async () => {
    const { result, rerender } = renderHook(useReads, { wrapper });
    await waitFor(() => expect(result.current.stats.isError).toBe(true));
    await waitFor(() => expect(result.current.suggestions.isError).toBe(true));

    status = READY;
    rerender();

    await waitFor(() => expect(result.current.stats.data).toEqual({ n: 1 }));
    await waitFor(() => expect(result.current.suggestions.data).toEqual({ n: 1 }));
  });
});
