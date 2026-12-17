/** Query key factory: the one place query keys are defined, so no hook hard-codes one. */

import type { SearchRequest, DocumentsQuery } from '../types';

export const queryKeys = {
  search: (req: SearchRequest) => ['search', req] as const,
  facets: () => ['facets'] as const,
  stats: () => ['stats'] as const,
  me: () => ['auth', 'me'] as const,
  setupStatus: () => ['setup', 'status'] as const,
  publicStats: () => ['stats', 'public'] as const,
  recentSearches: () => ['recent-searches'] as const,
  conversations: () => ['conversations'] as const,
  conversationLists: () => ['conversations', 'list'] as const,
  conversationList: (limit: number) => ['conversations', 'list', limit] as const,
  conversationPages: (pageSize: number) => ['conversations', 'list', 'pages', pageSize] as const,
  conversation: (id: string | null) => ['conversations', 'one', id] as const,
  users: () => ['users'] as const,
  apiKeys: () => ['api-keys'] as const,
  settings: () => ['settings'] as const,
  documents: (query: DocumentsQuery) => ['documents', query] as const,
  document: (id: number) => ['document', id] as const,
  documentText: (id: number) => ['document-text', id] as const,
  indexStatus: () => ['index', 'status'] as const,
  indexActivity: () => ['index', 'activity'] as const,
  failedDocuments: () => ['index', 'failed'] as const,
  correspondents: () => ['correspondents'] as const,
  documentTypes: () => ['document-types'] as const,
  tags: () => ['tags'] as const,
} as const;

/** The `me` query key — exported so `useAuth` and `ProtectedRoute` agree on it. */
export const ME_QUERY_KEY = ['auth', 'me'] as const;
