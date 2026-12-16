/** The jobs the AI does, and the pure logic that moves one job, or all of them, to a provider. */

import type { LlmProvider, ProviderCatalogue } from '../../api/types';
import type { Job } from './fieldModel/types';

export type { Job };

/** The jobs that run on a chat model; the search index runs on an embedding model. */
export type Step = Exclude<Job, 'index'>;

export const STEPS: readonly Step[] = ['ocr', 'classify', 'planner', 'notes', 'reader', 'answer'];

export interface JobDef {
  job: Job;
  /** Its name, the same everywhere it is shown. */
  label: string;
  /** Its name inside a sentence, as in "Used for: reading scans, sorting". */
  short: string;
  provider: string;
  model: string;
  /** The thinking level, or the search index's dimensions; none for a job with neither. */
  third?: string;
  /** True when the model key holds an ordered list, tried in turn. */
  list: boolean;
}

export const JOBS: readonly JobDef[] = [
  { job: 'ocr', label: 'Reading scans', short: 'reading scans', provider: 'OCR_PROVIDER', model: 'OCR_MODELS', third: 'OCR_REASONING_EFFORT', list: true },
  { job: 'classify', label: 'Sorting and tagging', short: 'sorting', provider: 'CLASSIFY_PROVIDER', model: 'CLASSIFY_MODELS', third: 'CLASSIFY_REASONING_EFFORT', list: true },
  { job: 'planner', label: 'Understanding questions', short: 'answers', provider: 'SEARCH_PLANNER_PROVIDER', model: 'SEARCH_PLANNER_MODEL', third: 'SEARCH_PLANNER_REASONING_EFFORT', list: false },
  { job: 'notes', label: 'Noting documents', short: 'answers', provider: 'SEARCH_NOTES_PROVIDER', model: 'SEARCH_NOTES_MODEL', list: false },
  { job: 'reader', label: 'Reading documents', short: 'answers', provider: 'SEARCH_READER_PROVIDER', model: 'SEARCH_READER_MODEL', list: false },
  { job: 'answer', label: 'Writing answers', short: 'answers', provider: 'SEARCH_ANSWER_PROVIDER', model: 'SEARCH_ANSWER_MODEL', third: 'SEARCH_ANSWER_REASONING_EFFORT', list: false },
  { job: 'index', label: 'Search index', short: 'search index', provider: 'EMBEDDING_PROVIDER', model: 'EMBEDDING_MODEL', third: 'EMBEDDING_DIMENSIONS', list: false },
];

export function jobDef(job: Job): JobDef {
  const def = JOBS.find((candidate) => candidate.job === job);
  if (def === undefined) throw new Error(`Unknown job "${job}"`);
  return def;
}

export const PROVIDER_NAMES: Record<LlmProvider, string> = {
  openai: 'OpenAI',
  anthropic: 'Anthropic',
  ollama: 'Ollama',
};

type Values = Readonly<Record<string, string>>;

function onlyChanged(values: Values, wanted: Record<string, string>): Record<string, string> {
  const changes: Record<string, string> = {};
  for (const [key, value] of Object.entries(wanted)) {
    if (values[key] !== value) changes[key] = value;
  }
  return changes;
}

/**
 * The model a job takes on `provider` when none is chosen, as the server picks it: the provider's
 * default, except that on Ollama the reader and the note writer run the answer job's own model
 * while that job is on Ollama too.
 */
export function defaultModel(values: Values, step: Step, provider: LlmProvider, catalogue: ProviderCatalogue): string {
  const defaults = catalogue.providers[provider].defaults[step];
  const answerModel = (values['SEARCH_ANSWER_MODEL'] ?? '').trim();
  if ((step === 'reader' || step === 'notes') && provider === 'ollama' && providersByJob(values).answer === 'ollama' && answerModel !== '') {
    return answerModel;
  }
  return 'models' in defaults ? defaults.models.join(',') : defaults.model;
}

/** The settings changes that put one job on `provider` with that provider's recommended values. */
export function applyStepProvider(
  values: Values,
  step: Step,
  provider: LlmProvider,
  catalogue: ProviderCatalogue,
): Record<string, string> {
  const keys = jobDef(step);
  const defaults = catalogue.providers[provider].defaults[step];
  const model = defaultModel(values, step, provider, catalogue);
  const effort = keys.third !== undefined && 'effort' in defaults ? { [keys.third]: defaults.effort } : {};
  return onlyChanged(values, { [keys.provider]: provider, [keys.model]: model, ...effort });
}

/**
 * The merged changes that put every chat job on `provider`, and LLM_PROVIDER with them, so the
 * setup wizard and Settings agree. The search index is never touched: it cannot run on Anthropic,
 * and moving it rebuilds the index.
 */
export function applyGlobalProvider(
  values: Values,
  provider: LlmProvider,
  catalogue: ProviderCatalogue,
): Record<string, string> {
  const changes: Record<string, string> = onlyChanged(values, { LLM_PROVIDER: provider });
  // The reader and note writer last, as their default can follow where the answer job has just moved.
  const followers: readonly Step[] = ['notes', 'reader'];
  for (const step of [...STEPS.filter((s) => !followers.includes(s)), ...followers]) {
    Object.assign(changes, applyStepProvider({ ...values, ...changes }, step, provider, catalogue));
  }
  return changes;
}

/** The dimensions a known search index model produces, or undefined. */
export function embeddingDimensions(catalogue: ProviderCatalogue | undefined, model: string): number | undefined {
  if (catalogue === undefined) return undefined;
  const id = model.trim();
  for (const entry of Object.values(catalogue.providers)) {
    const found = (entry.embedding_models ?? []).find((m) => m.id === id);
    if (found?.dimensions != null) return found.dimensions;
  }
  return undefined;
}

/**
 * The changes that move the search index to `provider`: its model and dimensions come along, as
 * the old provider's model would not run there.
 */
export function applyIndexProvider(
  values: Values,
  provider: 'openai' | 'ollama',
  catalogue: ProviderCatalogue,
): Record<string, string> {
  if ((values['EMBEDDING_PROVIDER'] || 'openai') === provider) return {};
  const model = catalogue.providers[provider].embedding_default ?? values['EMBEDDING_MODEL'] ?? '';
  const dimensions = embeddingDimensions(catalogue, model);
  return onlyChanged(values, {
    EMBEDDING_PROVIDER: provider,
    EMBEDDING_MODEL: model,
    ...(dimensions === undefined ? {} : { EMBEDDING_DIMENSIONS: String(dimensions) }),
  });
}

export type SetupDescription =
  | { kind: 'single'; provider: LlmProvider; embeddings: LlmProvider }
  | { kind: 'mixed'; byStep: Record<Step, LlmProvider>; embeddings: LlmProvider };

function providerOf(values: Values, key: string, fallback?: string): LlmProvider {
  const raw = values[key] || fallback;
  return raw === 'anthropic' || raw === 'ollama' ? raw : 'openai';
}

/** The provider each job runs on, the search index included. */
export function providersByJob(values: Values): Record<Job, LlmProvider> {
  const global = values['LLM_PROVIDER'];
  const byJob = Object.fromEntries(
    STEPS.map((step) => [step, providerOf(values, jobDef(step).provider, global)]),
  ) as Record<Job, LlmProvider>;
  // On the server the note writer and the reader follow the answer job, and the search index
  // ignores LLM_PROVIDER.
  byJob.notes = providerOf(values, jobDef('notes').provider, byJob.answer);
  byJob.reader = providerOf(values, jobDef('reader').provider, byJob.answer);
  byJob.index = providerOf(values, 'EMBEDDING_PROVIDER');
  return byJob;
}

/** Whether every job but the search index runs on one provider, and which provider each uses. */
export function describeSetup(values: Values): SetupDescription {
  const byJob = providersByJob(values);
  const { index: embeddings, ...byStep } = byJob;
  const first = byStep.ocr;
  if (STEPS.every((step) => byStep[step] === first)) {
    return { kind: 'single', provider: first, embeddings };
  }
  return { kind: 'mixed', byStep, embeddings };
}

export interface ChangeCounts {
  providers: number;
  models: number;
  efforts: number;
  other: number;
}

/** Counts changed keys by kind, for the save bar. LLM_PROVIDER follows the jobs and is not counted. */
export function summariseChanges(changedKeys: readonly string[]): ChangeCounts {
  const counts: ChangeCounts = { providers: 0, models: 0, efforts: 0, other: 0 };
  for (const key of changedKeys) {
    if (key === 'LLM_PROVIDER') continue;
    if (key.endsWith('_PROVIDER')) counts.providers += 1;
    else if (key.endsWith('_MODEL') || key.endsWith('_MODELS')) counts.models += 1;
    else if (key.endsWith('_REASONING_EFFORT')) counts.efforts += 1;
    else counts.other += 1;
  }
  return counts;
}
