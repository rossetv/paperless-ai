import { describe, expect, it } from 'vitest';
import type { ProviderModel } from '../../../api/types';
import { claudeModelOptions } from './AnthropicModelField';

function model(id: string, label: string, input: number | null, output: number | null): ProviderModel {
  return { id, label, input_per_mtok: input, output_per_mtok: output, cache_read_per_mtok: null, current: true };
}

describe('claudeModelOptions', () => {
  it('labels each model short enough for a phone, priced, with the default marked', () => {
    const options = claudeModelOptions(
      [
        model('claude-opus-5-5', 'Claude Opus 5.5', 4, 20),
        model('claude-haiku-5-5', 'Claude Haiku 5.5', 0.1, 0.5),
      ],
      'claude-opus-5-5',
    );
    expect(options.map((o) => o.label)).toEqual(['Opus 5.5 · $4/$20 · default', 'Haiku 5.5 · $0.10/$0.50']);
  });

  it('keeps "Claude" where the rest of the name would not say which model it is', () => {
    const options = claudeModelOptions([model('claude-3-old', 'Claude 3 Old', null, null)], undefined);
    expect(options.map((o) => o.label)).toEqual(['Claude 3 Old']);
  });
});
