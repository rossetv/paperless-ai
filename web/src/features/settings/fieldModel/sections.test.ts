import { describe, it, expect } from 'vitest';
import { SETTINGS_SECTIONS } from './sections';

describe('born-digital OCR-skip settings', () => {
  it('exposes born-digital OCR-skip fields', () => {
    const ocr = SETTINGS_SECTIONS.find((s) => s.id === 'ocr')!;
    const ocrFields = ocr.groups.flatMap((g) => [...g.fields, ...(g.advanced ?? [])]);
    expect(ocrFields.find((f) => f.key === 'OCR_SKIP_BORN_DIGITAL')!.control.kind).toBe('toggle');
    expect(ocrFields.find((f) => f.key === 'OCR_BORN_DIGITAL_MIN_CHARS')!.control.kind).toBe(
      'number',
    );
    // master switch must be visible, not buried in an advanced fold:
    const bornGroup = ocr.groups.find((g) => g.id === 'born-digital')!;
    expect(bornGroup.fields.some((f) => f.key === 'OCR_SKIP_BORN_DIGITAL')).toBe(true);

    const automation = SETTINGS_SECTIONS.find((s) => s.id === 'automation')!;
    const tagsGroup = automation.groups.find((g) => g.id === 'tags')!;
    const tag = tagsGroup.fields.find((f) => f.key === 'OCR_BORN_DIGITAL_TAG_ID')!;
    expect(tag.control.kind).toBe('number');
  });
});

describe('outbound TLS setting', () => {
  it('offers the self-hosted TLS floor as a 1.2/1.3 choice beside the network settings', () => {
    const automation = SETTINGS_SECTIONS.find((s) => s.id === 'automation')!;
    const workers = automation.groups.find((g) => g.id === 'workers')!;
    const field = (workers.advanced ?? []).find((f) => f.key === 'SELF_HOSTED_TLS_MIN_VERSION')!;
    expect(field.control.kind).toBe('segmented');
    if (field.control.kind === 'segmented') {
      expect(field.control.options.map((o) => o.value)).toEqual(['1.2', '1.3']);
    }
  });
});

describe('document limit settings', () => {
  it('offers the page and size limits as plain numbers that accept 0 for off', () => {
    const ocr = SETTINGS_SECTIONS.find((s) => s.id === 'ocr')!;
    const fields = ocr.groups.flatMap((g) => [...g.fields, ...(g.advanced ?? [])]);
    for (const key of ['OCR_MAX_PAGES', 'MAX_DOCUMENT_MB']) {
      const field = fields.find((f) => f.key === key)!;
      expect(field.control.kind).toBe('number');
      if (field.control.kind === 'number') {
        expect(field.control.min).toBe(0);
      }
    }
  });
});

describe('anthropic connection', () => {
  it('lists the Anthropic key as a secret in its own connections group', () => {
    const group = SETTINGS_SECTIONS.find((s) => s.id === 'connections')!.groups.find(
      (g) => g.id === 'anthropic',
    )!;
    const field = group.fields.find((f) => f.key === 'ANTHROPIC_API_KEY')!;
    expect(field.secret).toBe(true);
    expect(field.control.kind).toBe('secret');
  });
});

describe('Anthropic key hint', () => {
  it('names both ways to turn on encryption', () => {
    const connections = SETTINGS_SECTIONS.find((s) => s.id === 'connections')!;
    const field = connections.groups
      .flatMap((g) => g.fields)
      .find((f) => f.key === 'ANTHROPIC_API_KEY')!;
    expect(field.hint).toContain('APP_SECRET_KEY or APP_SECRET_KEY_FILE');
  });
});
