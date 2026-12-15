import { describe, it, expect } from 'vitest';
import {
  SETTINGS_PAGES,
  REASONING_EFFORT_OPTIONS,
  CLAUDE_EFFORT_OPTIONS,
  EMBEDDING_PROVIDER_OPTIONS,
  allFieldKeys,
  effortOptions,
  fieldByKey,
  parseKey,
  parseValue,
  serialiseValue,
} from './fieldModel';

const FIELDS = SETTINGS_PAGES.flatMap((page) => page.groups.flatMap((g) => [...g.fields, ...(g.advanced ?? [])]));

describe('settings field model', () => {
  it('never repeats a config key across the whole model', () => {
    const keys = allFieldKeys();
    expect(new Set(keys).size).toBe(keys.length);
  });

  it('gives every field a label, and every number field a finite minimum', () => {
    for (const field of FIELDS) {
      expect(field.label.length).toBeGreaterThan(0);
      if (field.control.kind === 'number') expect(Number.isFinite(field.control.min)).toBe(true);
    }
  });

  it('marks the three keys as secret', () => {
    expect(FIELDS.filter((f) => f.secret === true).map((f) => f.key).sort()).toEqual([
      'ANTHROPIC_API_KEY',
      'OPENAI_API_KEY',
      'PAPERLESS_TOKEN',
    ]);
  });

  it('parses a wire string to the type the control needs', () => {
    const numberField = fieldByKey('SEARCH_TOP_K')!;
    expect(parseValue(numberField, '10')).toBe(10);
    const toggleField = fieldByKey('OCR_INCLUDE_PAGE_MODELS')!;
    expect(parseValue(toggleField, 'true')).toBe(true);
    expect(parseValue(toggleField, 'false')).toBe(false);
    const listField = fieldByKey('OCR_MODELS')!;
    expect(parseValue(listField, 'a, b ,c')).toEqual(['a', 'b', 'c']);
    const textField = fieldByKey('PAPERLESS_URL')!;
    expect(parseValue(textField, 'http://x')).toBe('http://x');
  });

  it('parses a null wire value to the control empty value', () => {
    expect(parseValue(fieldByKey('SEARCH_TOP_K')!, null)).toBe(0);
    expect(parseValue(fieldByKey('OCR_MODELS')!, null)).toEqual([]);
    expect(parseValue(fieldByKey('PAPERLESS_URL')!, null)).toBe('');
  });

  it('serialises a typed value back to a wire string', () => {
    expect(serialiseValue(25)).toBe('25');
    expect(serialiseValue(true)).toBe('true');
    expect(serialiseValue(false)).toBe('false');
    expect(serialiseValue(['a', 'b'])).toBe('a, b');
    expect(serialiseValue('http://x')).toBe('http://x');
  });

  it('parses a tag id as a number, 0 for none', () => {
    expect(parseValue(fieldByKey('PRE_TAG_ID')!, '12')).toBe(12);
    expect(parseValue(fieldByKey('PRE_TAG_ID')!, null)).toBe(0);
  });

  it('carries LLM_PROVIDER in the draft though no page shows it, and nothing else unknown', () => {
    expect(parseKey('LLM_PROVIDER', 'anthropic')).toBe('anthropic');
    expect(allFieldKeys()).not.toContain('LLM_PROVIDER');
    expect(parseKey('NOT_A_SETTING', 'x')).toBeUndefined();
  });

  it('returns undefined for an unknown key without throwing', () => {
    expect(fieldByKey('NOT_A_SETTING')).toBeUndefined();
  });

  it('never offers Anthropic for the search index', () => {
    expect(EMBEDDING_PROVIDER_OPTIONS.map((o) => o.value)).toEqual(['openai', 'ollama']);
  });
});

describe('effortOptions', () => {
  it('offers the OpenAI levels on OpenAI and nothing on Ollama', () => {
    expect(effortOptions('openai', ['gpt-6-luna'])).toEqual(REASONING_EFFORT_OPTIONS);
    expect(effortOptions('ollama', ['gemma3:12b'])).toEqual([]);
  });

  it('offers thinking off on Claude only where the model can turn it off', () => {
    expect(effortOptions('anthropic', ['claude-sonnet-5-5'])).toEqual(CLAUDE_EFFORT_OPTIONS);
    expect(effortOptions('anthropic', ['claude-opus-5-5']).map((o) => o.value)).not.toContain('none');
    const mixed = effortOptions('anthropic', ['claude-opus-5-5', 'claude-sonnet-5-5']);
    expect(mixed.find((o) => o.value === 'none')?.label).toBe('Off where supported');
  });
});
