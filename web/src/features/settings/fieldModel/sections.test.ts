import { describe, it, expect } from 'vitest';
import { SETTINGS_PAGES, pageById, pageKeys } from './sections';
import { fieldByKey } from './helpers';

/** Where each key lives: every key editable in the app has exactly one page. */
const HOMES: Record<string, string[]> = {
  paperless: [
    'PAPERLESS_URL', 'PAPERLESS_TOKEN', 'PAPERLESS_PUBLIC_URL', 'ALLOW_INSECURE_HTTP', 'SELF_HOSTED_TLS_MIN_VERSION',
    'PRE_TAG_ID', 'POST_TAG_ID', 'ERROR_TAG_ID', 'OCR_BORN_DIGITAL_TAG_ID',
    'CLASSIFY_PRE_TAG_ID', 'CLASSIFY_POST_TAG_ID', 'OCR_PROCESSING_TAG_ID', 'CLASSIFY_PROCESSING_TAG_ID',
  ],
  ai: [
    'OPENAI_API_KEY', 'OPENAI_FLEX_TIER', 'ANTHROPIC_API_KEY', 'OLLAMA_BASE_URL',
    'OCR_PROVIDER', 'OCR_MODELS', 'OCR_REASONING_EFFORT',
    'CLASSIFY_PROVIDER', 'CLASSIFY_MODELS', 'CLASSIFY_REASONING_EFFORT',
    'SEARCH_PLANNER_PROVIDER', 'SEARCH_PLANNER_MODEL', 'SEARCH_PLANNER_REASONING_EFFORT',
    'SEARCH_JUDGE_PROVIDER', 'SEARCH_JUDGE_MODEL', 'SEARCH_JUDGE_REASONING_EFFORT',
    'SEARCH_READER_PROVIDER', 'SEARCH_READER_MODEL',
    'SEARCH_ANSWER_PROVIDER', 'SEARCH_ANSWER_MODEL', 'SEARCH_ANSWER_REASONING_EFFORT',
    'EMBEDDING_PROVIDER', 'EMBEDDING_MODEL', 'EMBEDDING_DIMENSIONS',
  ],
  reading: [
    'OCR_DPI', 'OCR_MAX_SIDE', 'OCR_MAX_PAGES', 'MAX_DOCUMENT_MB', 'PAGE_WORKERS',
    'OCR_SKIP_BORN_DIGITAL', 'OCR_BORN_DIGITAL_MIN_CHARS', 'OCR_INCLUDE_PAGE_MODELS', 'OCR_REFUSAL_MARKERS',
  ],
  sorting: [
    'CLASSIFY_TAG_LIMIT', 'CLASSIFY_DEFAULT_COUNTRY_TAG', 'CLASSIFY_MAX_PAGES', 'CLASSIFY_TAIL_PAGES',
    'CLASSIFY_MAX_CHARS', 'CLASSIFY_MAX_TOKENS', 'CLASSIFY_HEADERLESS_CHAR_LIMIT', 'CLASSIFY_TAXONOMY_LIMIT',
    'CLASSIFY_PERSON_FIELD_ID',
  ],
  search: [
    'SEARCH_TOP_K', 'SEARCH_RELEVANCE_MIN_SIMILARITY', 'SEARCH_RELEVANCE_TIER_STRONG',
    'SEARCH_GATE_JUDGE', 'SEARCH_IDENTITY_AWARE', 'SEARCH_MAX_REFINEMENTS', 'SEARCH_RELEVANCE_TIER_GOOD',
    'SEARCH_RELEVANCE_TIER_PARTIAL', 'SEARCH_JUDGE_RATIONALES',
    'CHUNK_SIZE', 'CHUNK_OVERLAP', 'RECONCILE_INTERVAL', 'DELETION_SWEEP_INTERVAL', 'EMBEDDING_MAX_CONCURRENT',
  ],
  system: [
    'DOCUMENT_WORKERS', 'LLM_MAX_CONCURRENT', 'POLL_INTERVAL', 'REQUEST_TIMEOUT', 'MAX_RETRIES',
    'MAX_RETRY_BACKOFF_SECONDS', 'SEARCH_SERVER_HOST', 'SEARCH_SERVER_PORT', 'SEARCH_MAX_CONCURRENT',
    'SEARCH_SESSION_TTL', 'LOG_LEVEL', 'LOG_FORMAT',
  ],
};

describe('settings pages', () => {
  it('give each of the 81 keys exactly the page it belongs on', () => {
    expect(SETTINGS_PAGES.map((page) => page.id)).toEqual(Object.keys(HOMES));
    for (const page of SETTINGS_PAGES) {
      expect([...pageKeys(page)].sort()).toEqual([...(HOMES[page.id] ?? [])].sort());
    }
    expect(SETTINGS_PAGES.flatMap(pageKeys)).toHaveLength(81);
  });

  it('keep every provider, model and thinking choice on the AI page', () => {
    const choice = /^(OCR|CLASSIFY|SEARCH_[A-Z]+|EMBEDDING|LLM)_(PROVIDER|MODELS?|REASONING_EFFORT)$/;
    for (const page of SETTINGS_PAGES.filter((candidate) => candidate.id !== 'ai')) {
      expect(pageKeys(page).filter((key) => choice.test(key))).toEqual([]);
    }
  });

  it('offer the self-hosted TLS floor as a 1.2/1.3 choice', () => {
    const control = fieldByKey('SELF_HOSTED_TLS_MIN_VERSION')!.control;
    expect(control.kind === 'segmented' && control.options.map((o) => o.value)).toEqual(['1.2', '1.3']);
  });

  it('take the page and size limits as plain numbers where 0 is off', () => {
    for (const key of ['OCR_MAX_PAGES', 'MAX_DOCUMENT_MB']) {
      const control = fieldByKey(key)!.control;
      expect(control.kind === 'number' && control.min).toBe(0);
    }
  });

  it('pick each Paperless tag from the tag list', () => {
    for (const key of HOMES['paperless']!.filter((k) => k.endsWith('_TAG_ID'))) {
      expect(fieldByKey(key)!.control.kind).toBe('tag');
    }
  });

  it('keep the born-digital switch in view, not folded under More', () => {
    const reading = pageById('reading');
    const shown = reading.groups.flatMap((group) => group.fields.map((field) => field.key));
    expect(shown).toContain('OCR_SKIP_BORN_DIGITAL');
  });

  it('say on the System page that the address and port wait for a restart', () => {
    const server = pageById('system').groups.find((group) =>
      group.fields.some((field) => field.key === 'SEARCH_SERVER_PORT'),
    )!;
    expect(server.note).toMatch(/restart/);
    expect(server.note).toMatch(/unreachable/);
  });

  it('says how a key is kept in plain words, leaving setup variable names to the docs', () => {
    for (const key of ['OPENAI_API_KEY', 'ANTHROPIC_API_KEY']) {
      expect(fieldByKey(key)!.hint).toMatch(/encrypted/);
      expect(fieldByKey(key)!.hint).not.toMatch(/[A-Z]+_[A-Z_]+/);
    }
  });
});
