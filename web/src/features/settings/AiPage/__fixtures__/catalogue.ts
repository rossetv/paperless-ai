/** A provider catalogue and form values shared by the AI settings tests. */

import type { ProviderCatalogue, ProviderModel } from '../../../../api/types';

function model(id: string, label: string, input: number | null, output: number | null, current = true): ProviderModel {
  return { id, label, input_per_mtok: input, output_per_mtok: output, cache_read_per_mtok: null, current };
}

export const CATALOGUE: ProviderCatalogue = {
  providers: {
    openai: {
      defaults: {
        ocr: { models: ['gpt-6-luna', 'gpt-6.1-terra'], effort: 'low' },
        classify: { models: ['gpt-6-luna', 'gpt-6.1-terra'], effort: 'low' },
        planner: { model: 'gpt-6.1-terra', effort: 'medium' },
        notes: { model: 'gpt-6-luna' },
        reader: { model: 'gpt-6.1-terra' },
        answer: { model: 'gpt-6.1-terra', effort: 'medium' },
      },
      models: [model('gpt-6-luna', 'gpt-6-luna', 0.25, 2), model('gpt-6.1-terra', 'gpt-6.1-terra', 1.25, 10)],
      embedding_models: [
        { id: 'text-embedding-3-small', label: 'text-embedding-3-small', dimensions: 1536, input_per_mtok: 0.02 },
        { id: 'text-embedding-3-large', label: 'text-embedding-3-large', dimensions: 3072, input_per_mtok: 0.13 },
      ],
      embedding_default: 'text-embedding-3-small',
    },
    anthropic: {
      defaults: {
        ocr: { models: ['claude-sonnet-5-5'], effort: 'low' },
        classify: { models: ['claude-sonnet-5-5'], effort: 'low' },
        planner: { model: 'claude-sonnet-5-5', effort: 'medium' },
        notes: { model: 'claude-haiku-5-5' },
        reader: { model: 'claude-sonnet-5-5' },
        answer: { model: 'claude-opus-5-5', effort: 'medium' },
      },
      models: [
        model('claude-3-old', 'Claude 3 Old', null, null, false),
        model('claude-opus-5-5', 'Claude Opus 5.5', 4, 20),
        model('claude-sonnet-5-5', 'Claude Sonnet 5.5', 2, 10),
        model('claude-haiku-5-5', 'Claude Haiku 5.5', 1, 5),
      ],
    },
    ollama: {
      defaults: {
        ocr: { models: ['gemma3:12b'], effort: 'low' },
        classify: { models: ['gemma3:12b'], effort: 'low' },
        planner: { model: 'gemma3:27b', effort: 'medium' },
        notes: { model: 'gemma3:27b' },
        reader: { model: 'gemma3:27b' },
        answer: { model: 'gemma3:27b', effort: 'medium' },
      },
      models: [],
      embedding_models: [{ id: 'nomic-embed-text', label: 'nomic-embed-text', dimensions: 768, input_per_mtok: null }],
      embedding_default: 'nomic-embed-text',
    },
  },
};
