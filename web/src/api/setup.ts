/** The first-run wizard's endpoints: the first admin, through the shared client, and the pipeline tags. */

import { useMutation } from '@tanstack/react-query';
import type { UseMutationResult } from '@tanstack/react-query';
import { BASE_URL, request, setup } from './client';
import type { SetupRequest, User } from './types';

/** A configured pipeline tag and whether Paperless has it; `tag_id` is null when turned off. */
export interface PipelineTagStatus {
  setting: string;
  tag_id: number | null;
  exists: boolean;
  name: string | null;
}

/** POST /api/setup/tags: the tag found, or made when `created`. */
export interface EnsuredTag {
  id: number;
  name: string;
  created: boolean;
}

export async function getPipelineTags(): Promise<PipelineTagStatus[]> {
  const body = await request<{ tags: PipelineTagStatus[] }>(`${BASE_URL}/api/setup/pipeline-tags`, {
    method: 'GET',
  });
  return body.tags;
}

/** Finds the Paperless tag with this name, ignoring case, or creates it. */
export function ensureTag(name: string): Promise<EnsuredTag> {
  return request<EnsuredTag>(`${BASE_URL}/api/setup/tags`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  });
}

/** Creates the first admin; the response's cookie signs them in. */
export async function createAdmin(body: SetupRequest): Promise<User> {
  return (await setup(body)).user;
}

/**
 * Create the first admin without touching the cached setup status or `me`: the wizard goes on
 * to its later steps as a signed-in admin, and a gate that read "setup done" now would drop it
 * out of the wizard. The wizard updates both caches when it finishes.
 */
export function useCreateAdmin(): UseMutationResult<User, Error, SetupRequest> {
  return useMutation({ mutationFn: createAdmin, meta: { skipSessionCheck: true } });
}
