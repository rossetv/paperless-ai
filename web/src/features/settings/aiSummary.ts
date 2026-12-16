/** Plain-words summaries of what the AI runs on, for the AI page, its links and the settings list. */

import type { LlmProvider, ProviderCatalogue } from '../../api/types';
import type { ConfigValue, SettingsDraft } from './fieldModel/types';
import { claudeEffortOptions } from './fieldModel/helpers';
import { JOBS, PROVIDER_NAMES, STEPS, jobDef, providersByJob } from './providerSwitch';
import type { Job } from './providerSwitch';

/** The draft as the strings the provider logic compares; a list is comma-joined. */
export function toStrings(values: SettingsDraft): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(values)) {
    out[key] = Array.isArray(value) ? value.join(',') : String(value);
  }
  return out;
}

export function modelIds(value: ConfigValue | string | undefined): string[] {
  const raw = Array.isArray(value) ? value : String(value ?? '').split(',');
  return raw.map((id) => id.trim()).filter((id) => id.length > 0);
}

/** A model's name as the catalogue gives it, else its id. */
export function modelLabel(catalogue: ProviderCatalogue | undefined, id: string): string {
  if (catalogue === undefined) return id;
  for (const entry of Object.values(catalogue.providers)) {
    const found = entry.models.find((model) => model.id === id) ?? (entry.embedding_models ?? []).find((m) => m.id === id);
    if (found !== undefined) return found.label;
  }
  return id;
}

const THINKING_WORDS: Record<string, string> = {
  none: 'Thinking off',
  low: 'Thinking low',
  medium: 'Thinking medium',
  high: 'Thinking high',
  xhigh: 'Thinking extra high',
  max: 'Thinking max',
};

/**
 * The thinking level a job runs at. A Claude job whose models cannot turn thinking off runs a
 * saved "none" at Low.
 */
export function shownEffort(provider: LlmProvider, models: readonly string[], effort: string): string {
  const value = effort.toLowerCase();
  if (provider === 'anthropic' && value === 'none' && !claudeEffortOptions(models).some((o) => o.value === 'none')) {
    return 'low';
  }
  return value;
}

/** What a job runs on, for a summary: the main model and its provider, then the rest, quieter. */
export interface JobSummary {
  provider: LlmProvider;
  /** The main model's name. */
  model: string;
  /** "6 backups · Thinking medium", or the search index's size; empty when there is nothing more to say. */
  details: string;
}

export function jobSummary(values: SettingsDraft, job: Job, catalogue: ProviderCatalogue | undefined): JobSummary {
  const def = jobDef(job);
  const provider = providersByJob(toStrings(values))[job];
  const models = modelIds(values[def.model]);
  const details: string[] = [];
  const backups = models.length - 1;
  if (backups > 0) details.push(backups === 1 ? '1 backup' : `${backups} backups`);
  if (job === 'index') {
    const dimensions = values['EMBEDDING_DIMENSIONS'];
    if (typeof dimensions === 'number' && dimensions > 0) details.push(`${dimensions.toLocaleString()} dimensions`);
  } else if (provider !== 'ollama' && def.third !== undefined) {
    const words = THINKING_WORDS[shownEffort(provider, models, String(values[def.third] ?? ''))];
    if (words !== undefined) details.push(words);
  }
  const first = models[0];
  return { provider, model: first === undefined ? 'No model' : modelLabel(catalogue, first), details: details.join(' · ') };
}

/** The first model a job tries, by name. */
export function firstModel(values: SettingsDraft, job: Job, catalogue: ProviderCatalogue | undefined): string {
  const first = modelIds(values[jobDef(job).model])[0];
  return first === undefined ? 'No model' : modelLabel(catalogue, first);
}

const QUESTION_JOBS: ReadonlySet<Job> = new Set(['planner', 'notes', 'reader', 'answer']);

/**
 * What a provider is used for, in job names and job order. The three question jobs are "answers"
 * when the provider runs all of them, and named one by one when it runs only some.
 */
export function usedFor(values: SettingsDraft, provider: LlmProvider): string[] {
  const byJob = providersByJob(toStrings(values));
  const mine = JOBS.filter((def) => byJob[def.job] === provider);
  const questions = mine.filter((def) => QUESTION_JOBS.has(def.job));
  return mine.flatMap((def) => {
    if (!QUESTION_JOBS.has(def.job)) return [def.short];
    if (questions.length < QUESTION_JOBS.size) return [def.label.toLowerCase()];
    return def === questions[0] ? ['answers'] : [];
  });
}

/** The providers something runs on, in a stable order. */
export function providersInUse(values: SettingsDraft): LlmProvider[] {
  const byJob = providersByJob(toStrings(values));
  return (['openai', 'anthropic', 'ollama'] as const).filter((provider) => Object.values(byJob).includes(provider));
}

/** "OpenAI for everything", "Anthropic · search index on OpenAI", or "Mixed". */
export function aiSummary(values: SettingsDraft): string {
  const byJob = providersByJob(toStrings(values));
  const first = byJob.ocr;
  if (!STEPS.every((step) => byJob[step] === first)) return 'Mixed';
  if (byJob.index === first) return `${PROVIDER_NAMES[first]} for everything`;
  return `${PROVIDER_NAMES[first]} · search index on ${PROVIDER_NAMES[byJob.index]}`;
}

/** What each provider needs before anything can run on it. */
export const CREDENTIALS: readonly { provider: LlmProvider; key: string; need: string; action: string }[] = [
  { provider: 'openai', key: 'OPENAI_API_KEY', need: 'needs a key', action: 'Add key' },
  { provider: 'anthropic', key: 'ANTHROPIC_API_KEY', need: 'needs a key', action: 'Add key' },
  { provider: 'ollama', key: 'OLLAMA_BASE_URL', need: 'needs an address', action: 'Add address' },
];

/**
 * The first provider something runs on that lacks its key or address, which the server would
 * refuse. The jobs come before the search index, so a switch names the provider just chosen.
 */
export function missingCredential(values: SettingsDraft): (typeof CREDENTIALS)[number] | undefined {
  const byJob = providersByJob(toStrings(values));
  const missing = CREDENTIALS.filter((c) => String(values[c.key] ?? '').trim() === '');
  return (
    missing.find((c) => STEPS.some((step) => byJob[step] === c.provider)) ??
    missing.find((c) => byJob.index === c.provider)
  );
}
