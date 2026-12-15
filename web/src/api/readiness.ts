/** The setup checklist: one client for the settings page and the first-run wizard. */

import { useQuery } from '@tanstack/react-query';
import type { UseQueryResult } from '@tanstack/react-query';
import { BASE_URL, request } from './client';
import { queryKeys } from './hooks/keys';

/** One check: a stable key, whether it passes, and a plain sentence on what to do. */
export interface ReadinessItem {
  key: string;
  ok: boolean;
  message: string;
}

/** Body of GET /api/setup/readiness. */
export interface Readiness {
  ready: boolean;
  /** The required secrets still unset. */
  missing: string[];
  items: ReadinessItem[];
}

// The indexer's first sync runs by itself once setup is done; there is nothing for a person to do.
const FIRST_SYNC_KEYS = new Set(['index_built', 'embeddings_ready']);

/** Whether a failing item is the indexer still catching up, which is progress and not a to-do. */
export function isFirstSync(item: ReadinessItem): boolean {
  return FIRST_SYNC_KEYS.has(item.key);
}

/** The failing items a person can act on: the first sync is left out. */
export function openItems(items: ReadinessItem[]): ReadinessItem[] {
  return items.filter((item) => !item.ok && !isFirstSync(item));
}

/** Before the first admin exists the checklist takes the setup token; after, the admin's session. */
export function getReadiness(token?: string): Promise<Readiness> {
  return request<Readiness>(`${BASE_URL}/api/setup/readiness`, {
    method: 'GET',
    ...(token === undefined ? {} : { headers: { 'X-Setup-Token': token } }),
  });
}

/**
 * The setup checklist, read fresh from the server. Keyed under settings, so a save, which
 * refreshes the settings, refreshes it too.
 */
export function useReadiness({ enabled = true }: { enabled?: boolean } = {}): UseQueryResult<Readiness, Error> {
  return useQuery({
    queryKey: [...queryKeys.settings(), 'readiness'],
    queryFn: () => getReadiness(),
    staleTime: 0,
    enabled,
  });
}
