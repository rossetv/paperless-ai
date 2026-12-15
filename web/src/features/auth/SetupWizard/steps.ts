import type { Readiness } from '../../../api/readiness';

export type StepId = 'token' | 'account' | 'connections' | 'tags' | 'done';

export const STEPS: ReadonlyArray<{ id: StepId; label: string }> = [
  { id: 'token', label: 'Setup token' },
  { id: 'account', label: 'Admin account' },
  { id: 'connections', label: 'Connections' },
  { id: 'tags', label: 'Tags' },
  { id: 'done', label: 'Done' },
];

export function stepIndex(id: StepId): number {
  return STEPS.findIndex((step) => step.id === id);
}

const CONNECTION_KEYS = new Set(['paperless_token', 'paperless_reachable', 'configuration']);

function isConnectionItem(key: string): boolean {
  return CONNECTION_KEYS.has(key) || key.endsWith('_key');
}

/**
 * Where a signed-in admin picks up: the first step the checklist says is not
 * done. Without a checklist nothing is known to be done, so connections.
 */
export function firstOpenStep(readiness: Readiness | undefined): StepId {
  if (readiness === undefined) return 'connections';
  const open = readiness.items.filter((item) => !item.ok).map((item) => item.key);
  if (open.some(isConnectionItem)) return 'connections';
  if (open.includes('pipeline_tags')) return 'tags';
  return 'done';
}
