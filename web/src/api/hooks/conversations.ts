/** The signed-in user's stored conversations: the lists, one thread, rename and delete. */

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { InfiniteData, UseInfiniteQueryResult, UseMutationResult, UseQueryResult } from '@tanstack/react-query';
import { deleteConversation, getConversation, getConversations, renameConversation } from '../client';
import type { ConversationListResponse, ConversationResponse, ConversationSummary } from '../types';
import { queryKeys } from './keys';

/** The most recently active conversations, at most `limit` of them. */
export function useConversations(limit: number): UseQueryResult<ConversationListResponse, Error> {
  return useQuery({
    queryKey: queryKeys.conversationList(limit),
    queryFn: () => getConversations(limit),
    // The home treats any error as having none to show.
    retry: false,
  });
}

/** Every conversation, `pageSize` at a time; the next page is fetched on request. */
export function useConversationPages(
  pageSize: number,
  enabled: boolean,
): UseInfiniteQueryResult<InfiniteData<ConversationListResponse, number>, Error> {
  return useInfiniteQuery({
    queryKey: queryKeys.conversationPages(pageSize),
    queryFn: ({ pageParam }) => getConversations(pageSize, pageParam),
    initialPageParam: 0,
    // A short page is the last one.
    getNextPageParam: (last, _pages, offset) => (last.conversations.length < pageSize ? undefined : offset + pageSize),
    enabled,
    retry: false,
  });
}

/**
 * One conversation with all its turns; disabled while `id` is null. It is
 * dropped from the cache as soon as nothing shows it, so opening it again
 * always reads what is stored now.
 */
export function useConversation(id: string | null): UseQueryResult<ConversationResponse, Error> {
  return useQuery({
    queryKey: queryKeys.conversation(id),
    queryFn: () => getConversation(id as string),
    enabled: id !== null,
    gcTime: 0,
    // A 404 (deleted, or never this person's) does not change on retry.
    retry: false,
  });
}

/** PATCH /api/conversations/{id}; the lists and the open thread take the new title. */
export function useRenameConversation(): UseMutationResult<ConversationSummary, Error, { id: string; title: string }> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, title }) => renameConversation(id, title),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.conversations() }),
  });
}

/** DELETE /api/conversations/{id}; the lists drop it. */
export function useDeleteConversation(): UseMutationResult<void, Error, string> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: deleteConversation,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.conversationLists() }),
  });
}
