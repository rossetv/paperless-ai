/** Form data shared by the API-key create and edit panels. */
import type { ApiKey, ApiScope } from '../../api/types';

/** The selectable scopes, with their human descriptions. */
export const SCOPES: { id: ApiScope; label: string; description: string }[] = [
  { id: 'api', label: 'REST API', description: 'Search and read documents from scripts and apps, under /api.' },
  { id: 'mcp', label: 'MCP', description: 'Let an assistant search your documents through the MCP server at /mcp.' },
  { id: 'admin', label: 'Admin', description: 'Manage users and other keys. Give this sparingly.' },
];

/** The scope's name as people read it. */
export function scopeLabel(scope: ApiScope): string {
  return SCOPES.find((s) => s.id === scope)?.label ?? scope;
}

/** Expiry quick-pick options, in days. `null` means "never expires". */
export const EXPIRY_CHOICES: { label: string; days: number | null }[] = [
  { label: 'Never', days: null },
  { label: '7 days', days: 7 },
  { label: '30 days', days: 30 },
  { label: '90 days', days: 90 },
  { label: '365 days', days: 365 },
];

/** Convert a day-count to an ISO expiry timestamp, or null for "never". */
export function expiryIso(days: number | null): string | null {
  if (days === null) return null;
  const d = new Date();
  d.setDate(d.getDate() + days);
  return d.toISOString();
}

/** A key as the list returns it: the daily token use and limit are newer fields (a limit of 0 means none). */
export type KeyWithUsage = ApiKey & {
  tokens_used_today?: number;
  daily_token_quota?: number;
};

export type KeyState = 'active' | 'expired' | 'revoked';

export function keyStateOf(key: ApiKey, now: number = Date.now()): KeyState {
  if (key.revoked_at !== null) return 'revoked';
  if (key.expires_at !== null && new Date(key.expires_at).getTime() < now) return 'expired';
  return 'active';
}
