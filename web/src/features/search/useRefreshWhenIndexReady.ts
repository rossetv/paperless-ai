import React from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { SUGGESTIONS_KEY } from '../../api/ask';
import { useIndexStatus } from '../../api/hooks';
import { queryKeys } from '../../api/hooks/keys';

/**
 * The document count and the suggested questions are refused while the index
 * cannot answer, and nothing asks again. When a sync seen running ends, they
 * are fetched again.
 */
export function useRefreshWhenIndexReady(): void {
  const status = useIndexStatus().data;
  const queryClient = useQueryClient();
  const sawBuilding = React.useRef(false);

  const building = status !== undefined && (status.rebuilding != null || status.sync_progress != null);
  const ready = status !== undefined && !building;

  React.useEffect(() => {
    if (building) sawBuilding.current = true;
    if (!ready || !sawBuilding.current) return;
    sawBuilding.current = false;
    void queryClient.invalidateQueries({ queryKey: queryKeys.stats() });
    void queryClient.invalidateQueries({ queryKey: SUGGESTIONS_KEY });
  }, [building, ready, queryClient]);
}
