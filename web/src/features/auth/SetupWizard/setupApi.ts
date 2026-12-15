/** The first-run endpoints the setup wizard calls beyond the shared client. */

import { BASE_URL, request } from '../../../api/client';
import type { User } from '../../../api/types';

/** One line of the setup checklist; `key` is stable, `message` is a plain next step. */
export interface ReadinessItem {
  key: string;
  ok: boolean;
  message: string;
}

/** GET /api/setup/readiness. */
export interface Readiness {
  ready: boolean;
  missing: string[];
  items: ReadinessItem[];
}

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

/** Before the first admin exists these endpoints take the setup token; after, the admin's session. */
function tokenHeaders(token: string | undefined): Record<string, string> {
  return token === undefined ? {} : { 'X-Setup-Token': token };
}

export function getReadiness(token?: string): Promise<Readiness> {
  return request<Readiness>(`${BASE_URL}/api/setup/readiness`, {
    method: 'GET',
    headers: tokenHeaders(token),
  });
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
