import { useQuery } from '@tanstack/react-query';
import type { UseQueryResult } from '@tanstack/react-query';
import { BASE_URL, request } from '../../../api/client';
import { queryKeys } from '../../../api/hooks/keys';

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

/**
 * The setup checklist, read fresh from the server. Keyed under settings, so a save, which
 * refreshes the settings, refreshes it too.
 */
export function useReadiness(): UseQueryResult<Readiness, Error> {
  return useQuery({
    queryKey: [...queryKeys.settings(), 'readiness'],
    queryFn: () => request<Readiness>(`${BASE_URL}/api/setup/readiness`, { method: 'GET' }),
    staleTime: 0,
  });
}
