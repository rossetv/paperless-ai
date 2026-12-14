/** A provider catalogue and form values shared by the card's tests and stories. */

import type { ProviderCatalogue, ProviderModel } from '../../../../api/types';

function model(id: string, label: string, input: number | null, output: number | null): ProviderModel {
  return { id, label, input_per_mtok: input, output_per_mtok: output, cache_read_per_mtok: null, current: true };
}

export const CATALOGUE: ProviderCatalogue = {
  providers: {
    openai: {
      defaults: {
        ocr: { models: ['gpt-6-luna', 'gpt-6.1-terra'], effort: 'low' },
        classify: { models: ['gpt-6-luna', 'gpt-6.1-terra'], effort: 'low' },
        planner: { model: 'gpt-6.1-terra', effort: 'medium' },
        judge: { model: 'gpt-6-luna', effort: 'low' },
        answer: { model: 'gpt-6.1-terra', effort: 'medium' },
      },
      models: [model('gpt-6-luna', 'gpt-6-luna', 0.25, 2), model('gpt-6.1-terra', 'gpt-6.1-terra', 1.25, 10)],
    },
    anthropic: {
      defaults: {
        ocr: { models: ['claude-sonnet-5-5'], effort: 'low' },
        classify: { models: ['claude-sonnet-5-5'], effort: 'low' },
        planner: { model: 'claude-sonnet-5-5', effort: 'medium' },
        judge: { model: 'claude-sonnet-5-5', effort: 'low' },
        answer: { model: 'claude-opus-5-5', effort: 'medium' },
      },
      models: [
        model('claude-opus-5-5', 'Claude Opus 5.5', 4, 20),
        model('claude-sonnet-5-5', 'Claude Sonnet 5.5', 2, 10),
        model('claude-3-old', 'Claude 3 Old', null, null),
      ],
    },
    ollama: {
      defaults: {
        ocr: { models: ['gemma3:12b'], effort: 'low' },
        classify: { models: ['gemma3:12b'], effort: 'low' },
        planner: { model: 'gemma3:27b', effort: 'medium' },
        judge: { model: 'gemma3:12b', effort: 'low' },
        answer: { model: 'gemma3:27b', effort: 'medium' },
      },
      models: [],
    },
  },
};

/** Every step on OpenAI with its defaults; embeddings on OpenAI. */
export const SAVED_OPENAI: Record<string, string> = {
  LLM_PROVIDER: 'openai',
  OCR_PROVIDER: 'openai',
  OCR_MODELS: 'gpt-6-luna,gpt-6.1-terra',
  OCR_REASONING_EFFORT: 'low',
  CLASSIFY_PROVIDER: 'openai',
  CLASSIFY_MODELS: 'gpt-6-luna,gpt-6.1-terra',
  CLASSIFY_REASONING_EFFORT: 'low',
  SEARCH_PLANNER_PROVIDER: 'openai',
  SEARCH_PLANNER_MODEL: 'gpt-6.1-terra',
  SEARCH_PLANNER_REASONING_EFFORT: 'medium',
  SEARCH_JUDGE_PROVIDER: 'openai',
  SEARCH_JUDGE_MODEL: 'gpt-6-luna',
  SEARCH_JUDGE_REASONING_EFFORT: 'low',
  SEARCH_ANSWER_PROVIDER: 'openai',
  SEARCH_ANSWER_MODEL: 'gpt-6.1-terra',
  SEARCH_ANSWER_REASONING_EFFORT: 'medium',
  EMBEDDING_PROVIDER: 'openai',
  EMBEDDING_MODEL: 'text-embedding-3-small',
  OPENAI_API_KEY: '********',
  ANTHROPIC_API_KEY: '********',
};

/** The form after pressing Anthropic on {@link SAVED_OPENAI}, before saving. */
export const DRAFT_ANTHROPIC: Record<string, string> = {
  ...SAVED_OPENAI,
  OCR_PROVIDER: 'anthropic',
  OCR_MODELS: 'claude-sonnet-5-5',
  CLASSIFY_PROVIDER: 'anthropic',
  CLASSIFY_MODELS: 'claude-sonnet-5-5',
  SEARCH_PLANNER_PROVIDER: 'anthropic',
  SEARCH_PLANNER_MODEL: 'claude-sonnet-5-5',
  SEARCH_JUDGE_PROVIDER: 'anthropic',
  SEARCH_JUDGE_MODEL: 'claude-sonnet-5-5',
  SEARCH_ANSWER_PROVIDER: 'anthropic',
  SEARCH_ANSWER_MODEL: 'claude-opus-5-5',
};

/** Only the search answer moved to Anthropic, saved that way. */
export const SAVED_MIXED: Record<string, string> = {
  ...SAVED_OPENAI,
  SEARCH_ANSWER_PROVIDER: 'anthropic',
  SEARCH_ANSWER_MODEL: 'claude-opus-5-5',
};
