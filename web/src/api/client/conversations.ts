/** The signed-in user's stored conversations: list, read, rename and delete. */

import type { ConversationListResponse, ConversationResponse, ConversationSummary } from '../types';
import { BASE_URL, request } from './core';

const path = (id: string): string => `${BASE_URL}/api/conversations/${encodeURIComponent(id)}`;

/** GET /api/conversations — a page of conversations, the most recently active first. */
export async function getConversations(limit: number, offset = 0): Promise<ConversationListResponse> {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  return request<ConversationListResponse>(`${BASE_URL}/api/conversations?${params.toString()}`, { method: 'GET' });
}

/** GET /api/conversations/{id} — one conversation with every turn as it was shown; 404 when it is not the caller's. */
export async function getConversation(id: string): Promise<ConversationResponse> {
  return request<ConversationResponse>(path(id), { method: 'GET' });
}

/** PATCH /api/conversations/{id} — rename it; the server trims the title and refuses one outside 1–80 characters. */
export async function renameConversation(id: string, title: string): Promise<ConversationSummary> {
  return request<ConversationSummary>(path(id), {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title }),
  });
}

/** DELETE /api/conversations/{id}. */
export async function deleteConversation(id: string): Promise<void> {
  return request<void>(path(id), { method: 'DELETE' });
}
