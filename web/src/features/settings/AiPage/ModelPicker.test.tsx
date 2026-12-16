import { render, screen } from '@testing-library/react';
import { ModelPicker, modelOptions } from './ModelPicker';
import { CATALOGUE } from './__fixtures__/catalogue';
import type { ProviderCatalogue } from '../../../api/types';

/** The catalogue as a key that lists only an older Claude and none of the recommended ones. */
const LISTED_WITHOUT_DEFAULTS: ProviderCatalogue = {
  providers: {
    ...CATALOGUE.providers,
    anthropic: {
      ...CATALOGUE.providers.anthropic,
      models: CATALOGUE.providers.anthropic.models.filter((m) => m.id === 'claude-3-old'),
    },
  },
};

describe('modelOptions', () => {
  it('always offers the models a switch to the provider picks, even when its list leaves them out', () => {
    const ids = modelOptions(LISTED_WITHOUT_DEFAULTS, 'anthropic', 'claude-sonnet-5-5').map((o) => o.id);
    expect(ids).toEqual(expect.arrayContaining(['claude-sonnet-5-5', 'claude-opus-5-5', 'claude-3-old']));
  });
});

describe('an Ollama model that cannot call tools', () => {
  const catalogue: ProviderCatalogue = {
    providers: {
      ...CATALOGUE.providers,
      ollama: {
        ...CATALOGUE.providers.ollama,
        models: [
          { id: 'tiny:1b', label: 'tiny:1b', input_per_mtok: null, output_per_mtok: null, cache_read_per_mtok: null, current: true, can_answer: false },
          { id: 'big:8b', label: 'big:8b', input_per_mtok: null, output_per_mtok: null, cache_read_per_mtok: null, current: true, can_answer: true },
        ],
      },
    },
  };
  const label = (answering: boolean, id: string): string | undefined =>
    modelOptions(catalogue, 'ollama', undefined, false, answering).find((o) => o.id === id)?.label;

  it('is marked as unable to answer questions in the answering-agent picker only', () => {
    expect(label(true, 'tiny:1b')).toContain('cannot answer questions');
    expect(label(true, 'big:8b')).not.toContain('cannot answer questions');
    expect(label(false, 'tiny:1b')).not.toContain('cannot answer questions');
  });
});

describe('ModelPicker', () => {
  it('shows a recommended model as itself, not as Other with a typed id', () => {
    const options = modelOptions(LISTED_WITHOUT_DEFAULTS, 'anthropic', 'claude-sonnet-5-5');
    render(<ModelPicker id="m" label="Model" value="claude-sonnet-5-5" options={options} placeholder="" onChange={() => {}} />);
    expect(screen.getByRole('combobox', { name: 'Model' })).toHaveValue('claude-sonnet-5-5');
    expect(screen.queryByRole('textbox')).toBeNull();
  });
});
