import { describe, expect, it } from 'vitest';
import type { LlmProvider, ProviderCatalogue } from '../../api/types';
import {
  applyGlobalProvider,
  applyIndexProvider,
  applyStepProvider,
  describeSetup,
  summariseChanges,
} from './providerSwitch';
import { CATALOGUE } from './AiPage/__fixtures__/catalogue';

function entry(tag: string) {
  return {
    defaults: {
      ocr: { models: [`${tag}-ocr-a`, `${tag}-ocr-b`], effort: `${tag}-e1` },
      classify: { models: [`${tag}-cls`], effort: `${tag}-e2` },
      planner: { model: `${tag}-plan`, effort: `${tag}-e3` },
      notes: { model: `${tag}-notes` },
      reader: { model: `${tag}-read` },
      answer: { model: `${tag}-ans`, effort: `${tag}-e5` },
    },
    models: [],
  };
}

const catalogue: ProviderCatalogue = {
  providers: { openai: entry('o'), anthropic: entry('a'), ollama: entry('l') },
};

const allOn = (p: LlmProvider): Record<string, string> => ({
  OCR_PROVIDER: p,
  CLASSIFY_PROVIDER: p,
  SEARCH_ANSWER_PROVIDER: p,
});

describe('applyStepProvider', () => {
  it('sets provider, CSV models and effort for a list step', () => {
    expect(applyStepProvider({}, 'ocr', 'anthropic', catalogue)).toEqual({
      OCR_PROVIDER: 'anthropic',
      OCR_MODELS: 'a-ocr-a,a-ocr-b',
      OCR_REASONING_EFFORT: 'a-e1',
    });
  });

  it('sets a single model for the answering agent', () => {
    expect(applyStepProvider({}, 'answer', 'anthropic', catalogue)).toEqual({
      SEARCH_ANSWER_PROVIDER: 'anthropic',
      SEARCH_ANSWER_MODEL: 'a-ans',
      SEARCH_ANSWER_REASONING_EFFORT: 'a-e5',
    });
  });

  it('returns only keys whose value changes', () => {
    const values = { CLASSIFY_PROVIDER: 'openai', CLASSIFY_MODELS: 'o-cls' };
    expect(applyStepProvider(values, 'classify', 'openai', catalogue)).toEqual({
      CLASSIFY_REASONING_EFFORT: 'o-e2',
    });
  });
});

describe('applyGlobalProvider', () => {
  it('moves the answering agent to the model it takes on Ollama, and asks no retired key', () => {
    const changes = applyGlobalProvider({ ...allOn('openai'), SEARCH_ANSWER_MODEL: 'o-ans' }, 'ollama', catalogue);

    expect(changes['SEARCH_ANSWER_MODEL']).toBe('l-ans');
    expect(Object.keys(changes).filter((key) => /SEARCH_(PLANNER|READER|NOTES)/.test(key))).toEqual([]);
  });

  it('changes every chat job and LLM_PROVIDER, and never the search index', () => {
    const values = { LLM_PROVIDER: 'openai', EMBEDDING_PROVIDER: 'openai', EMBEDDING_MODEL: 'x' };
    const changes = applyGlobalProvider(values, 'anthropic', catalogue);
    expect(Object.keys(changes)).toHaveLength(10);
    expect(changes['LLM_PROVIDER']).toBe('anthropic');
    expect(Object.keys(changes).some((k) => k.startsWith('EMBEDDING_'))).toBe(false);
    expect(changes['SEARCH_ANSWER_MODEL']).toBe('a-ans');
  });

  it('is empty when already fully on that provider', () => {
    const once = applyGlobalProvider({}, 'ollama', catalogue);
    expect(applyGlobalProvider(once, 'ollama', catalogue)).toEqual({});
  });
});

describe('applyIndexProvider', () => {
  it('moves the search index with a model and width that provider can run', () => {
    expect(
      applyIndexProvider({ EMBEDDING_PROVIDER: 'openai', EMBEDDING_MODEL: 'text-embedding-3-small' }, 'ollama', CATALOGUE),
    ).toEqual({ EMBEDDING_PROVIDER: 'ollama', EMBEDDING_MODEL: 'nomic-embed-text', EMBEDDING_DIMENSIONS: '768' });
  });

  it('keeps the model chosen when the index is already on that provider', () => {
    const values = { EMBEDDING_PROVIDER: 'openai', EMBEDDING_MODEL: 'text-embedding-3-large', EMBEDDING_DIMENSIONS: '3072' };
    expect(applyIndexProvider(values, 'openai', CATALOGUE)).toEqual({});
  });
});

describe('describeSetup', () => {
  it('reports a single provider, with embeddings separate', () => {
    expect(describeSetup({ ...allOn('anthropic'), EMBEDDING_PROVIDER: 'openai' })).toEqual({
      kind: 'single',
      provider: 'anthropic',
      embeddings: 'openai',
    });
  });

  it('detects a mixed setup and lists each step', () => {
    const d = describeSetup({ ...allOn('openai'), SEARCH_ANSWER_PROVIDER: 'ollama' });
    expect(d.kind).toBe('mixed');
    if (d.kind === 'mixed') {
      expect(d.byStep.answer).toBe('ollama');
      expect(d.byStep.ocr).toBe('openai');
    }
  });

  it('falls back to LLM_PROVIDER, then openai', () => {
    expect(describeSetup({ LLM_PROVIDER: 'ollama' })).toMatchObject({
      kind: 'single',
      provider: 'ollama',
    });
    expect(describeSetup({})).toMatchObject({ kind: 'single', provider: 'openai' });
  });

  it('reads the provider set for answers, not LLM_PROVIDER, when it is set', () => {
    const d = describeSetup({ LLM_PROVIDER: 'openai', SEARCH_ANSWER_PROVIDER: 'ollama' });
    expect(d.kind).toBe('mixed');
    if (d.kind === 'mixed') expect(d.byStep.answer).toBe('ollama');
  });

  it('resolves unset embeddings to openai whatever LLM_PROVIDER is', () => {
    expect(describeSetup({ LLM_PROVIDER: 'anthropic' }).embeddings).toBe('openai');
  });
});

describe('summariseChanges', () => {
  it('counts by key suffix', () => {
    expect(
      summariseChanges([
        'OCR_PROVIDER',
        'OCR_MODELS',
        'SEARCH_ANSWER_MODEL',
        'SEARCH_ANSWER_REASONING_EFFORT',
        'PAPERLESS_URL',
      ]),
    ).toEqual({ providers: 1, models: 2, efforts: 1, other: 1 });
  });
});
