/** Helpers over the settings field model: key enumeration, field look-up, value parsing. */

import type { ConfigValue, SettingsField } from './types';
import { CLAUDE_EFFORT_OPTIONS, REASONING_EFFORT_OPTIONS, SETTINGS_PAGES } from './sections';

/** Claude families that can turn thinking off, as `_THINKING_OFF` in common/anthropic_chat.py. */
const THINKING_OFF_FAMILIES: ReadonlySet<string> = new Set([
  'claude-sonnet-5-5',
  'claude-sonnet-5',
  'claude-haiku-5-5',
]);

function canTurnThinkingOff(model: string): boolean {
  return THINKING_OFF_FAMILIES.has(model.trim().replace(/-\d{8}$/, ''));
}

/**
 * Claude's effort options for a job running `models`. Each model takes "none" on its own: those
 * that can turn thinking off do, the others run at Low with thinking on. So thinking off is
 * offered when any model can, and on a mixed chain its label says it holds only where supported.
 */
export function claudeEffortOptions(models: readonly string[]): typeof CLAUDE_EFFORT_OPTIONS {
  const able = models.filter(canTurnThinkingOff).length;
  if (able === 0) return CLAUDE_EFFORT_OPTIONS.filter((option) => option.value !== 'none');
  if (able === models.length) return CLAUDE_EFFORT_OPTIONS;
  return CLAUDE_EFFORT_OPTIONS.map((option) =>
    option.value === 'none' ? { ...option, label: 'Off where supported' } : option,
  );
}

/** The thinking levels a job on `provider` running `models` offers; Ollama has none. */
export function effortOptions(
  provider: string,
  models: readonly string[],
): { value: string; label: string }[] {
  if (provider === 'anthropic') return claudeEffortOptions(models);
  if (provider === 'openai') return REASONING_EFFORT_OPTIONS;
  return [];
}

/** Keys the screen carries in its draft without a field of their own: the switch writes them. */
export const HIDDEN_KEYS: ReadonlySet<string> = new Set(['LLM_PROVIDER']);

function allFields(): SettingsField[] {
  return SETTINGS_PAGES.flatMap((page) => page.groups.flatMap((group) => [...group.fields, ...(group.advanced ?? [])]));
}

/** Every config key the model defines, in display order, "More" fields included. */
export function allFieldKeys(): string[] {
  return allFields().map((field) => field.key);
}

/** Look up a field descriptor by config key, or `undefined` if unknown. */
export function fieldByKey(key: string): SettingsField | undefined {
  return allFields().find((field) => field.key === key);
}

/** The typed draft value for a wire string, for a field or a hidden key; undefined for any other key. */
export function parseKey(key: string, raw: string | null): ConfigValue | undefined {
  const field = fieldByKey(key);
  if (field !== undefined) return parseValue(field, raw);
  return HIDDEN_KEYS.has(key) ? (raw ?? '') : undefined;
}

/**
 * Parse a wire string to the typed value the field's control needs. A `null` wire value parses
 * to the control's empty value, so an unedited field round-trips as unchanged.
 */
export function parseValue(field: SettingsField, raw: string | null): ConfigValue {
  const control = field.control;
  if (control.kind === 'number' || control.kind === 'duration' || control.kind === 'tag') {
    const n = raw === null ? NaN : Number(raw);
    return Number.isFinite(n) ? n : 0;
  }
  if (control.kind === 'select') {
    const n = raw === null ? NaN : Number(raw);
    return Number.isFinite(n) ? n : control.fallback;
  }
  if (control.kind === 'toggle') {
    return raw === 'true' || raw === 'True' || raw === '1';
  }
  if (control.kind === 'list') {
    if (raw === null || raw.trim() === '') return [];
    return raw.split(',').map((p) => p.trim()).filter((p) => p.length > 0);
  }
  return raw ?? '';
}

/** The inverse of {@link parseValue}: the config table stores only strings. */
export function serialiseValue(value: ConfigValue): string {
  if (Array.isArray(value)) return value.join(', ');
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  return String(value);
}
