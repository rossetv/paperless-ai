/** The first-run endpoints beyond the shared client: the first admin and the pipeline tags. */

import { useMutation } from '@tanstack/react-query';
import type { UseMutationResult } from '@tanstack/react-query';
import { BASE_URL, request } from './client';
import type { User } from './types';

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

/** POST /api/setup: the setup token and the first admin; empty optional fields are left out. */
export interface CreateAdminRequest {
  token: string;
  username: string;
  password: string;
  display_name?: string;
  email?: string;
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
export async function createAdmin(body: CreateAdminRequest): Promise<User> {
  const response = await request<{ user: User }>(`${BASE_URL}/api/setup`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return response.user;
}

/**
 * Create the first admin without touching the cached setup status or `me`: the wizard goes on
 * to its later steps as a signed-in admin, and a gate that read "setup done" now would drop it
 * out of the wizard. The wizard updates both caches when it finishes.
 */
export function useCreateAdmin(): UseMutationResult<User, Error, CreateAdminRequest> {
  return useMutation({ mutationFn: createAdmin, meta: { skipSessionCheck: true } });
}
