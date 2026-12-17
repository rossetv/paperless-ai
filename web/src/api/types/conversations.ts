/** Stored conversation wire types; they mirror `src/search/wire/conversations.py`. */

import type { FilterRequest, SearchResponse } from './search';

/** One conversation as the list shows it. */
export interface ConversationSummary {
  id: string;
  /** The written summary or the person's own name for it; the first question until there is one. */
  title: string;
  /** How many questions it holds. */
  questions: number;
  created_at: string;
  /** When a question was last answered in it; a rename leaves it as it was. */
  updated_at: string;
}

/** Response body for GET /api/conversations — newest activity first. */
export interface ConversationListResponse {
  conversations: ConversationSummary[];
}

/** One question of a stored conversation, with what was shown for it. */
export interface ConversationTurn {
  question: string;
  answer: string;
  /** The answer as it was shown, its `conversation_id` null; null for a turn kept as text only. */
  result: SearchResponse | null;
  /** The filters and document scope it was asked under; null when it had none. */
  filters: (FilterRequest & { document_ids?: number[] }) | null;
}

/** Response body for GET /api/conversations/{id}: the whole thread, oldest first. */
export interface ConversationResponse {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  turns: ConversationTurn[];
}
