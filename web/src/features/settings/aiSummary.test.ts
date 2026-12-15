import { aiSummary, jobSummary, missingCredential, providersInUse, usedFor } from './aiSummary';
import { CATALOGUE } from './AiPage/__fixtures__/catalogue';
import type { SettingsDraft } from './fieldModel';

const ON = (provider: string): SettingsDraft => ({
  OCR_PROVIDER: provider,
  CLASSIFY_PROVIDER: provider,
  SEARCH_PLANNER_PROVIDER: provider,
  SEARCH_JUDGE_PROVIDER: provider,
  SEARCH_ANSWER_PROVIDER: provider,
  EMBEDDING_PROVIDER: 'openai',
  OPENAI_API_KEY: '********',
  ANTHROPIC_API_KEY: '',
  OLLAMA_BASE_URL: '',
});

describe('aiSummary', () => {
  it('says whether one provider runs everything, everything but the index, or a mix', () => {
    expect(aiSummary(ON('openai'))).toBe('OpenAI for everything');
    expect(aiSummary(ON('anthropic'))).toBe('Anthropic · search index on OpenAI');
    expect(aiSummary({ ...ON('openai'), SEARCH_ANSWER_PROVIDER: 'anthropic' })).toBe('Mixed');
  });
});

describe('usedFor', () => {
  it('names each job once, the three question jobs as answers', () => {
    expect(usedFor(ON('anthropic'), 'anthropic')).toEqual(['reading scans', 'sorting', 'answers']);
    expect(usedFor(ON('anthropic'), 'openai')).toEqual(['search index']);
    expect(usedFor(ON('anthropic'), 'ollama')).toEqual([]);
  });

  it('counts the search index as a use, so its provider is checked', () => {
    expect(providersInUse({ ...ON('anthropic'), EMBEDDING_PROVIDER: 'ollama' })).toEqual(['anthropic', 'ollama']);
  });
});

describe('jobSummary', () => {
  it('names the provider, the models in order and the thinking', () => {
    const values = { ...ON('openai'), OCR_MODELS: ['gpt-6-luna', 'gpt-6.1-terra'], OCR_REASONING_EFFORT: 'none' };
    expect(jobSummary(values, 'ocr', CATALOGUE)).toBe('OpenAI · gpt-6-luna, then gpt-6.1-terra · thinking off');
  });

  it('shows a saved thinking off as Low on a Claude model that cannot turn it off', () => {
    const values = { ...ON('anthropic'), SEARCH_ANSWER_MODEL: 'claude-opus-5-5', SEARCH_ANSWER_REASONING_EFFORT: 'none' };
    expect(jobSummary(values, 'answer', CATALOGUE)).toBe('Anthropic · Claude Opus 5.5 · thinking low');
  });

  it('says no thinking for Ollama, and the size of the search index', () => {
    expect(jobSummary({ ...ON('ollama'), SEARCH_JUDGE_MODEL: 'gemma3:12b' }, 'judge', CATALOGUE)).toBe('Ollama · gemma3:12b');
    const index = { ...ON('openai'), EMBEDDING_MODEL: 'text-embedding-3-small', EMBEDDING_DIMENSIONS: 1536 };
    expect(jobSummary(index, 'index', CATALOGUE)).toBe('OpenAI · text-embedding-3-small · 1,536 dimensions');
  });
});

describe('missingCredential', () => {
  it('names the provider a job runs on before one only the search index needs', () => {
    expect(missingCredential({ ...ON('anthropic'), OPENAI_API_KEY: '' })?.provider).toBe('anthropic');
    expect(missingCredential({ ...ON('anthropic'), ANTHROPIC_API_KEY: 'sk-ant', OPENAI_API_KEY: '' })?.provider).toBe('openai');
  });

  it('asks Ollama for an address, and nothing when every provider in use is set', () => {
    expect(missingCredential(ON('ollama'))).toMatchObject({ provider: 'ollama', need: 'needs an address' });
    expect(missingCredential(ON('openai'))).toBeUndefined();
  });
});
