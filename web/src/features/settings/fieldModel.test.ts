import { describe, it, test, expect } from 'vitest';
import {
  SETTINGS_SECTIONS,
  MODEL_OPTIONS,
  REASONING_EFFORT_OPTIONS,
  allFieldKeys,
  fieldByKey,
  parseValue,
  serialiseValue,
  CLAUDE_EFFORT_OPTIONS,
  PROVIDER_OPTIONS,
} from './fieldModel';

describe('settings field model', () => {
  it('defines exactly seven sections', () => {
    expect(SETTINGS_SECTIONS).toHaveLength(7);
  });

  it('uses the seven expected section anchor ids in pipeline order', () => {
    // No standalone "providers" section: the provider is chosen per step.
    expect(SETTINGS_SECTIONS.map((s) => s.id)).toEqual([
      'connections',
      'ocr',
      'classification',
      'indexing',
      'search',
      'automation',
      'logging',
    ]);
  });

  it('gives every section a stable anchor id and a title', () => {
    for (const section of SETTINGS_SECTIONS) {
      expect(section.id).toMatch(/^[a-z]+(-[a-z]+)*$/);
      expect(section.title.length).toBeGreaterThan(0);
      expect(section.groups.length).toBeGreaterThan(0);
    }
  });

  it('every group has a non-empty id, title, and at least one field', () => {
    for (const section of SETTINGS_SECTIONS) {
      for (const group of section.groups) {
        expect(group.id.length).toBeGreaterThan(0);
        expect(group.title.length).toBeGreaterThan(0);
        expect(group.fields.length).toBeGreaterThan(0);
      }
    }
  });

  it('never repeats a config key across the whole model', () => {
    const keys = allFieldKeys();
    expect(new Set(keys).size).toBe(keys.length);
  });

  it('gives every field a non-empty label and a control kind', () => {
    for (const section of SETTINGS_SECTIONS) {
      for (const group of section.groups) {
        const allFields = [...group.fields, ...(group.advanced ?? [])];
        for (const field of allFields) {
          expect(field.label.length).toBeGreaterThan(0);
          expect(field.control.kind).toBeTruthy();
        }
      }
    }
  });

  it('gives every number field a finite minimum', () => {
    for (const section of SETTINGS_SECTIONS) {
      for (const group of section.groups) {
        const allFields = [...group.fields, ...(group.advanced ?? [])];
        for (const field of allFields) {
          if (field.control.kind === 'number') {
            expect(Number.isFinite(field.control.min)).toBe(true);
          }
        }
      }
    }
  });

  it('marks the two known secret keys as secret', () => {
    const secret = allFieldKeys().filter((k) => {
      for (const section of SETTINGS_SECTIONS) {
        for (const group of section.groups) {
          const allFields = [...group.fields, ...(group.advanced ?? [])];
          const f = allFields.find((field) => field.key === k);
          if (f) return f.secret === true;
        }
      }
      return false;
    });
    expect(secret).toEqual(
      expect.arrayContaining(['PAPERLESS_TOKEN', 'OPENAI_API_KEY']),
    );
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

  it('places PAPERLESS_URL in the connections/paperless group', () => {
    const connections = SETTINGS_SECTIONS.find((s) => s.id === 'connections')!;
    const paperless = connections.groups.find((g) => g.id === 'paperless')!;
    expect(paperless.fields.map((f) => f.key)).toContain('PAPERLESS_URL');
  });

  it('structures connections into paperless/openai/anthropic/ollama groups (no provider strip)', () => {
    const connections = SETTINGS_SECTIONS.find((s) => s.id === 'connections')!;
    const groupIds = connections.groups.map((g) => g.id);
    expect(groupIds).toEqual(['paperless', 'openai', 'anthropic', 'ollama']);
  });

  it('fieldByKey resolves a key nested inside any group', () => {
    expect(fieldByKey('EMBEDDING_MODEL')).toBeDefined();
    expect(fieldByKey('EMBEDDING_MODEL')?.key).toBe('EMBEDDING_MODEL');
    expect(fieldByKey('ERROR_TAG_ID')).toBeDefined();
    expect(fieldByKey('__unknown__')).toBeUndefined();
  });

  it('allFieldKeys contains OCR_MODELS and CLASSIFY_MODELS', () => {
    const keys = allFieldKeys();
    expect(keys).toContain('OCR_MODELS');
    expect(keys).toContain('CLASSIFY_MODELS');
  });

  it('allFieldKeys contains SEARCH_PLANNER_REASONING_EFFORT as a reasoning sub-key', () => {
    expect(allFieldKeys()).toContain('SEARCH_PLANNER_REASONING_EFFORT');
  });

  it('allFieldKeys contains an advanced key (OCR_REFUSAL_MARKERS)', () => {
    expect(allFieldKeys()).toContain('OCR_REFUSAL_MARKERS');
  });

  it('allFieldKeys does NOT contain AI_MODELS (replaced by OCR_MODELS/CLASSIFY_MODELS)', () => {
    expect(allFieldKeys()).not.toContain('AI_MODELS');
  });

  it('allFieldKeys does NOT contain a never-surfaced key', () => {
    expect(allFieldKeys()).not.toContain('SEARCH_CACHE_TTL_SECONDS');
  });

  it('fieldByKey resolves SEARCH_PLANNER_REASONING_EFFORT (reasoning sub-key) as defined', () => {
    expect(fieldByKey('SEARCH_PLANNER_REASONING_EFFORT')).toBeDefined();
  });

  it('fieldByKey also resolves SEARCH_ANSWER_REASONING_EFFORT and SEARCH_JUDGE_REASONING_EFFORT', () => {
    expect(fieldByKey('SEARCH_ANSWER_REASONING_EFFORT')).toBeDefined();
    expect(fieldByKey('SEARCH_JUDGE_REASONING_EFFORT')).toBeDefined();
  });

  it('allFieldKeys includes no duplicates even with advanced/reasoningKey logic applied', () => {
    const keys = allFieldKeys();
    expect(new Set(keys).size).toBe(keys.length);
  });

  it('allFieldKeys still returns all group.fields keys', () => {
    const expected = SETTINGS_SECTIONS.flatMap((s) =>
      s.groups.flatMap((g) => g.fields.map((f) => f.key)),
    );
    const result = allFieldKeys();
    for (const k of expected) {
      expect(result).toContain(k);
    }
  });

  it('fieldByKey returns undefined for an unknown key and does not throw', () => {
    expect(fieldByKey('__nonexistent_key__')).toBeUndefined();
  });

  it('advanced groups are present in the new model', () => {
    // At least one group must have an advanced array.
    const hasAdvanced = SETTINGS_SECTIONS.some((s) =>
      s.groups.some((g) => g.advanced !== undefined && g.advanced.length > 0),
    );
    expect(hasAdvanced).toBe(true);
  });

  it('co-locates provider, conditional model and gated reasoning per search sub-step', () => {
    const search = SETTINGS_SECTIONS.find((s) => s.id === 'search')!;
    const models = search.groups.find((g) => g.id === 'models')!;
    const keys = models.fields.map((f) => f.key);
    for (const stage of ['PLANNER', 'JUDGE', 'ANSWER'] as const) {
      expect(keys).toContain(`SEARCH_${stage}_PROVIDER`);
      expect(keys).toContain(`SEARCH_${stage}_MODEL`);
      expect(keys).toContain(`SEARCH_${stage}_REASONING_EFFORT`);

      // OpenAI dropdown or free-text Ollama model, keyed on this sub-step's own provider.
      const model = models.fields.find((f) => f.key === `SEARCH_${stage}_MODEL`)!;
      expect(model.control.kind).toBe('conditional');
      if (model.control.kind === 'conditional') {
        expect(model.control.on).toBe(`SEARCH_${stage}_PROVIDER`);
        expect(model.control.variants['openai']?.kind).toBe('select');
        expect(model.control.fallback.kind).toBe('text');
      }

      // Reasoning effort shows on OpenAI and Anthropic, not Ollama.
      const reasoning = models.fields.find(
        (f) => f.key === `SEARCH_${stage}_REASONING_EFFORT`,
      )!;
      expect(reasoning.visibleWhen).toEqual({
        key: `SEARCH_${stage}_PROVIDER`,
        equals: ['openai', 'anthropic'],
      });
    }
  });

  it('OCR imaging group carries advanced fields with OCR_INCLUDE_PAGE_MODELS and OCR_REFUSAL_MARKERS', () => {
    const ocr = SETTINGS_SECTIONS.find((s) => s.id === 'ocr')!;
    const imaging = ocr.groups.find((g) => g.id === 'imaging')!;
    expect(imaging.advanced).toBeDefined();
    const advancedKeys = imaging.advanced!.map((f) => f.key);
    expect(advancedKeys).toContain('OCR_INCLUDE_PAGE_MODELS');
    expect(advancedKeys).toContain('OCR_REFUSAL_MARKERS');
  });

  // Per-step provider selection

  it('has no standalone "providers" section and no LLM_PROVIDER field', () => {
    // LLM_PROVIDER survives only as a hidden back-compat seed with no UI control.
    expect(SETTINGS_SECTIONS.find((s) => s.id === 'providers')).toBeUndefined();
    expect(allFieldKeys()).not.toContain('LLM_PROVIDER');
  });

  it('co-locates a Provider segmented at the top of the OCR and Classification model cards', () => {
    for (const [section, key] of [
      ['ocr', 'OCR_PROVIDER'],
      ['classification', 'CLASSIFY_PROVIDER'],
    ] as const) {
      const model = SETTINGS_SECTIONS.find((s) => s.id === section)!.groups.find(
        (g) => g.id === 'model',
      )!;
      const field = model.fields.find((f) => f.key === key)!;
      expect(field).toBeDefined();
      expect(field.label).toBe('Provider');
      expect(field.control.kind).toBe('segmented');
      if (field.control.kind === 'segmented') {
        expect(field.control.options.map((o) => o.value)).toEqual(['openai', 'anthropic', 'ollama']);
      }
    }
  });

  it('locks the Ollama provider option until its connection is configured', () => {
    const provider = SETTINGS_SECTIONS.find((s) => s.id === 'ocr')!
      .groups.find((g) => g.id === 'model')!
      .fields.find((f) => f.key === 'OCR_PROVIDER')!;
    if (provider.control.kind === 'segmented') {
      const ollama = provider.control.options.find((o) => o.value === 'ollama')!;
      expect(ollama.disabledWhenEmpty).toBe('OLLAMA_BASE_URL');
    }
  });

  it('hides a step reasoning-effort row when that step is on Ollama', () => {
    const reasoning = SETTINGS_SECTIONS.find((s) => s.id === 'ocr')!
      .groups.find((g) => g.id === 'model')!
      .fields.find((f) => f.key === 'OCR_REASONING_EFFORT')!;
    expect(reasoning.visibleWhen).toEqual({
      key: 'OCR_PROVIDER',
      equals: ['openai', 'anthropic'],
    });
  });

  it('co-locates EMBEDDING_PROVIDER first in the indexing/embeddings group', () => {
    const embeddings = SETTINGS_SECTIONS.find((s) => s.id === 'indexing')!
      .groups.find((g) => g.id === 'embeddings')!;
    expect(embeddings.fields[0]!.key).toBe('EMBEDDING_PROVIDER');
  });

  it('the indexing/embeddings group still holds EMBEDDING_MODEL and EMBEDDING_DIMENSIONS', () => {
    const indexing = SETTINGS_SECTIONS.find((s) => s.id === 'indexing')!;
    const embeddings = indexing.groups.find((g) => g.id === 'embeddings')!;
    const keys = embeddings.fields.map((f) => f.key);
    expect(keys).toContain('EMBEDDING_MODEL');
    expect(keys).toContain('EMBEDDING_DIMENSIONS');
  });

  it('EMBEDDING_MODEL is a conditional control: select for OpenAI, text for Ollama', () => {
    const field = fieldByKey('EMBEDDING_MODEL')!;
    expect(field).toBeDefined();
    const control = field.control;
    expect(control.kind).toBe('conditional');
    if (control.kind === 'conditional') {
      expect(control.on).toBe('EMBEDDING_PROVIDER');
      expect(control.variants['openai']?.kind).toBe('select');
      expect(control.fallback.kind).toBe('text');
    }
  });

  it('connection card subtitles are neutral, with no role-selection language', () => {
    const connections = SETTINGS_SECTIONS.find((s) => s.id === 'connections')!;
    const openai = connections.groups.find((g) => g.id === 'openai')!;
    const ollama = connections.groups.find((g) => g.id === 'ollama')!;

    // The cards describe the service itself, not which role it serves.
    for (const group of [openai, ollama]) {
      expect(group.subtitle).not.toMatch(/whichever you set to/i);
      expect(group.subtitle).not.toMatch(/selected provider/i);
    }
    expect(openai.subtitle).toBe("OpenAI's hosted chat, vision and embedding API.");
    expect(ollama.subtitle).toBe('A local Ollama server (OpenAI-compatible endpoint).');
  });

  it("connections has no 'provider' group", () => {
    const connections = SETTINGS_SECTIONS.find((s) => s.id === 'connections')!;
    expect(connections.groups.find((g) => g.id === 'provider')).toBeUndefined();
  });

  it('allFieldKeys includes EMBEDDING_PROVIDER', () => {
    expect(allFieldKeys()).toContain('EMBEDDING_PROVIDER');
  });

  // Model options, reasoning-effort set and flex tier toggle

  test('MODEL_OPTIONS is the gpt-6 family, cheapest first', () => {
    expect(MODEL_OPTIONS.map((o) => o.value)).toEqual([
      'gpt-6-luna',
      'gpt-6.1-terra',
      'gpt-6.2-sol',
    ]);
  });

  test('REASONING_EFFORT_OPTIONS matches the live OpenAI effort set', () => {
    expect(REASONING_EFFORT_OPTIONS.map((o) => o.value)).toEqual([
      'none',
      'low',
      'medium',
      'high',
      'xhigh',
    ]);
  });

  test('OPENAI_FLEX_TIER renders as a toggle in the OpenAI connections group', () => {
    const field = fieldByKey('OPENAI_FLEX_TIER');
    expect(field?.control.kind).toBe('toggle');
  });

  test('ALLOW_INSECURE_HTTP renders as a toggle in the Paperless connections group', () => {
    const field = fieldByKey('ALLOW_INSECURE_HTTP');
    expect(field?.control.kind).toBe('toggle');
    const connections = SETTINGS_SECTIONS.find((s) => s.id === 'connections');
    const paperless = connections?.groups.find((g) => g.id === 'paperless');
    expect(paperless?.fields.map((f) => f.key)).toContain('ALLOW_INSECURE_HTTP');
  });

  describe('anthropic provider', () => {
    const stepProviderKeys = [
      'OCR_PROVIDER',
      'CLASSIFY_PROVIDER',
      'SEARCH_PLANNER_PROVIDER',
      'SEARCH_JUDGE_PROVIDER',
      'SEARCH_ANSWER_PROVIDER',
    ];

    test('every AI step offers OpenAI, Anthropic and Ollama, Ollama locked on its URL', () => {
      for (const key of stepProviderKeys) {
        const control = fieldByKey(key)!.control;
        expect(control.kind).toBe('segmented');
        if (control.kind !== 'segmented') continue;
        expect(control.options.map((o) => [o.value, o.label])).toEqual([
          ['openai', 'OpenAI'],
          ['anthropic', 'Anthropic'],
          ['ollama', 'Ollama'],
        ]);
        expect(control.options.find((o) => o.value === 'anthropic')!.disabledWhenEmpty).toBeUndefined();
        expect(control.options.find((o) => o.value === 'ollama')!.disabledWhenEmpty).toBe(
          'OLLAMA_BASE_URL',
        );
      }
      expect(PROVIDER_OPTIONS).toHaveLength(3);
    });

    test('embeddings never offer Anthropic', () => {
      const control = fieldByKey('EMBEDDING_PROVIDER')!.control;
      expect(control.kind).toBe('segmented');
      if (control.kind === 'segmented') {
        expect(control.options.map((o) => o.value)).toEqual(['openai', 'ollama']);
      }
    });

    test('Claude effort levels run from thinking off to max', () => {
      expect(CLAUDE_EFFORT_OPTIONS.map((o) => [o.value, o.label])).toEqual([
        ['none', 'Low, thinking off'],
        ['low', 'Low'],
        ['medium', 'Medium'],
        ['high', 'High'],
        ['xhigh', 'Extra high'],
        ['max', 'Max'],
      ]);
    });

    test('each step shows OpenAI effort tiers on OpenAI and Claude tiers on Anthropic', () => {
      for (const key of [
        'OCR_REASONING_EFFORT',
        'CLASSIFY_REASONING_EFFORT',
        'SEARCH_PLANNER_REASONING_EFFORT',
        'SEARCH_JUDGE_REASONING_EFFORT',
        'SEARCH_ANSWER_REASONING_EFFORT',
      ]) {
        const control = fieldByKey(key)!.control;
        expect(control.kind).toBe('conditional');
        if (control.kind !== 'conditional') continue;
        const openai = control.variants['openai'];
        const anthropic = control.variants['anthropic'];
        expect(openai?.kind === 'segmented' && openai.options).toEqual(REASONING_EFFORT_OPTIONS);
        expect(anthropic?.kind === 'segmented' && anthropic.options).toEqual(
          CLAUDE_EFFORT_OPTIONS,
        );
      }
    });

    test('search steps pick a Claude model from the catalogue on Anthropic', () => {
      for (const [stage, step] of [
        ['PLANNER', 'planner'],
        ['JUDGE', 'judge'],
        ['ANSWER', 'answer'],
      ] as const) {
        const control = fieldByKey(`SEARCH_${stage}_MODEL`)!.control;
        expect(control.kind === 'conditional' && control.variants['anthropic']).toEqual({
          kind: 'anthropic-model',
          step,
        });
      }
    });

    test('the Flex switch says it applies to OpenAI steps only', () => {
      expect(fieldByKey('OPENAI_FLEX_TIER')!.hint).toMatch(/OpenAI steps only/);
    });
  });
});
