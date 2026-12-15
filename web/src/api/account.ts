/**
 * The signed-in user's own account: profile and password. Everything here acts
 * on the session's user, never on another account.
 */

import { useMutation, useQueryClient } from '@tanstack/react-query';
import type { UseMutationResult } from '@tanstack/react-query';
import { BASE_URL, request } from './client';
import { queryKeys } from './hooks/keys';
import type { ApiKey, MeResponse } from './types';

/** Body for PATCH /api/auth/me. A field left out stays; `email: ""` removes the email. */
export interface UpdateOwnAccountRequest {
  display_name?: string;
  email?: string;
}

/** Body for POST /api/auth/me/password. */
export interface ChangeOwnPasswordRequest {
  current_password: string;
  new_password: string;
}

/** PATCH /api/auth/me. */
export async function updateOwnAccount(body: UpdateOwnAccountRequest): Promise<MeResponse> {
  return request<MeResponse>(`${BASE_URL}/api/auth/me`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

/**
 * POST /api/auth/me/password. Resolves on 204 and ends the user's other sessions.
 * A wrong current password is a 400, not a 401: the caller stays signed in.
 */
export async function changeOwnPassword(body: ChangeOwnPasswordRequest): Promise<void> {
  return request<void>(`${BASE_URL}/api/auth/me/password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

/** Save the own profile and put the answer in the `me` cache, so the account menu follows at once. */
export function useUpdateOwnAccount(): UseMutationResult<MeResponse, Error, UpdateOwnAccountRequest> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: updateOwnAccount,
    onSuccess: (data) => {
      queryClient.setQueryData<MeResponse>(queryKeys.me(), data);
    },
  });
}

export function useChangeOwnPassword(): UseMutationResult<void, Error, ChangeOwnPasswordRequest> {
  return useMutation({ mutationFn: changeOwnPassword });
}

/** A key as the server returns it: the daily token use and limit are newer fields (a limit of 0 means none). */
export type KeyWithUsage = ApiKey & {
  tokens_used_today?: number;
  daily_token_quota?: number;
};
