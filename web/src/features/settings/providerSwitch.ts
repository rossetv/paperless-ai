/** Pure logic for switching the LLM provider of one pipeline step or all of them. */

import type { LlmProvider, ProviderCatalogue } from '../../api/types';

export type Step = 'ocr' | 'classify' | 'planner' | 'judge' | 'answer';

export const STEPS: readonly Step[] = ['ocr', 'classify', 'planner', 'judge', 'answer'];

interface StepKeys {
  provider: string;
  model: string;
  effort: string;
  /** True when the model key holds a comma-separated list. */
  list: boolean;
}

const STEP_KEYS: Record<Step, StepKeys> = {
  ocr: {
    provider: 'OCR_PROVIDER',
    model: 'OCR_MODELS',
    effort: 'OCR_REASONING_EFFORT',
    list: true,
  },
  classify: {
    provider: 'CLASSIFY_PROVIDER',
    model: 'CLASSIFY_MODELS',
    effort: 'CLASSIFY_REASONING_EFFORT',
    list: true,
  },
  planner: {
    provider: 'SEARCH_PLANNER_PROVIDER',
    model: 'SEARCH_PLANNER_MODEL',
    effort: 'SEARCH_PLANNER_REASONING_EFFORT',
    list: false,
  },
  judge: {
    provider: 'SEARCH_JUDGE_PROVIDER',
    model: 'SEARCH_JUDGE_MODEL',
    effort: 'SEARCH_JUDGE_REASONING_EFFORT',
    list: false,
  },
  answer: {
    provider: 'SEARCH_ANSWER_PROVIDER',
    model: 'SEARCH_ANSWER_MODEL',
    effort: 'SEARCH_ANSWER_REASONING_EFFORT',
    list: false,
  },
};

type Values = Readonly<Record<string, string>>;

/** The settings changes that put one step on `provider` with that provider's defaults. */
export function applyStepProvider(
  values: Values,
  step: Step,
  provider: LlmProvider,
  catalogue: ProviderCatalogue,
): Record<string, string> {
  const keys = STEP_KEYS[step];
  const defaults = catalogue.providers[provider].defaults[step];
  const model = 'models' in defaults ? defaults.models.join(',') : defaults.model;
  const wanted: Record<string, string> = {
    [keys.provider]: provider,
    [keys.model]: model,
    [keys.effort]: defaults.effort,
  };
  const changes: Record<string, string> = {};
  for (const [key, value] of Object.entries(wanted)) {
    if (values[key] !== value) changes[key] = value;
  }
  return changes;
}

/** The merged changes that put all five steps on `provider`; embeddings are never touched. */
export function applyGlobalProvider(
  values: Values,
  provider: LlmProvider,
  catalogue: ProviderCatalogue,
): Record<string, string> {
  const changes: Record<string, string> = {};
  for (const step of STEPS) {
    Object.assign(changes, applyStepProvider(values, step, provider, catalogue));
  }
  return changes;
}

export type SetupDescription =
  | { kind: 'single'; provider: LlmProvider; embeddings: LlmProvider }
  | { kind: 'mixed'; byStep: Record<Step, LlmProvider>; embeddings: LlmProvider };

function providerOf(values: Values, key: string, fallback?: string): LlmProvider {
  const raw = values[key] || fallback;
  return raw === 'anthropic' || raw === 'ollama' ? raw : 'openai';
}

/** Whether every step runs on one provider, and which provider each step uses. */
export function describeSetup(values: Values): SetupDescription {
  const global = values['LLM_PROVIDER'];
  const byStep = Object.fromEntries(
    STEPS.map((step) => [step, providerOf(values, STEP_KEYS[step].provider, global)]),
  ) as Record<Step, LlmProvider>;
  // The server's judge follows the planner, and embeddings ignore LLM_PROVIDER.
  byStep.judge = providerOf(values, STEP_KEYS.judge.provider, byStep.planner);
  const embeddings = providerOf(values, 'EMBEDDING_PROVIDER');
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

/** Counts changed keys by kind, for the save bar. */
export function summariseChanges(changedKeys: readonly string[]): ChangeCounts {
  const counts: ChangeCounts = { providers: 0, models: 0, efforts: 0, other: 0 };
  for (const key of changedKeys) {
    if (key.endsWith('_PROVIDER')) counts.providers += 1;
    else if (key.endsWith('_MODEL') || key.endsWith('_MODELS')) counts.models += 1;
    else if (key.endsWith('_REASONING_EFFORT')) counts.efforts += 1;
    else counts.other += 1;
  }
  return counts;
}

/** The step each provider settings key belongs to; embeddings are not a step. */
export const STEP_BY_PROVIDER_KEY: Readonly<Record<string, Step>> = Object.fromEntries(
  STEPS.map((step) => [STEP_KEYS[step].provider, step]),
);

/** The model settings key of each step's effort key. */
export const MODEL_KEY_BY_EFFORT_KEY: Readonly<Record<string, string>> = Object.fromEntries(
  STEPS.map((step) => [STEP_KEYS[step].effort, STEP_KEYS[step].model]),
);
