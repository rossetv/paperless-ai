import { useQuery, type UseQueryResult } from '@tanstack/react-query';
import { BASE_URL, request } from '../../api/client';

export interface Suggestion {
  question: string;
  kind: 'correspondent' | 'document_type' | 'tag' | 'recent';
}

export interface SuggestionsResponse {
  suggestions: Suggestion[];
}

/** GET /api/suggestions: starter questions built from the archive's own names and newest documents. */
export function useSuggestions(): UseQueryResult<SuggestionsResponse, Error> {
  return useQuery({
    queryKey: ['search', 'suggestions'],
    queryFn: () => request<SuggestionsResponse>(`${BASE_URL}/api/suggestions`, { method: 'GET' }),
    // They change only when the indexer runs; an older server has no such route.
    staleTime: 60_000,
    retry: false,
  });
}
