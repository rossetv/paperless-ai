import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { SettingsSection } from './SettingsSection';
import { CATALOGUE } from '../AiProviderCard/__fixtures__/catalogue';
import { effortControl } from '../fieldModel';
import type { SettingsDraft, SettingsSection as SectionModel } from '../fieldModel';

const SECTION: SectionModel = {
  id: 'demo',
  title: 'Demo Section',
  subtitle: 'A test section.',
  groups: [
    {
      id: 'group-a',
      title: 'Group A',
      subtitle: 'First group.',
      fields: [
        {
          key: 'TEXT_KEY',
          label: 'Text field',
          hint: 'a text field',
          control: { kind: 'text' },
        },
        {
          key: 'NUM_KEY',
          label: 'Number field',
          hint: 'a number field',
          control: { kind: 'number', min: 0, suffix: 's' },
        },
        {
          key: 'BOOL_KEY',
          label: 'Toggle field',
          hint: 'a toggle field',
          control: { kind: 'toggle' },
        },
      ],
    },
    {
      id: 'group-b',
      title: 'Group B',
      subtitle: 'Second group.',
      fields: [
        {
          key: 'SEG_KEY',
          label: 'Segmented field',
          hint: 'a segmented field',
          control: {
            kind: 'segmented',
            options: [
              { value: 'a', label: 'A' },
              { value: 'b', label: 'B' },
            ],
          },
        },
        {
          key: 'SECRET_KEY',
          label: 'Secret field',
          hint: 'a secret field',
          control: { kind: 'secret' },
          secret: true,
        },
        {
          key: 'LIST_KEY',
          label: 'List field',
          hint: 'a list field',
          control: { kind: 'list' },
        },
      ],
    },
  ],
};

const SECTION_WITH_ADVANCED: SectionModel = {
  id: 'advanced-demo',
  title: 'Advanced Demo',
  subtitle: 'Tests advanced disclosure.',
  groups: [
    {
      id: 'group-adv',
      title: 'Group with Advanced',
      fields: [
        {
          key: 'MAIN_FIELD',
          label: 'Main field',
          hint: 'A primary field',
          control: { kind: 'text' },
        },
      ],
      advanced: [
        {
          key: 'ADV_FIELD',
          label: 'Advanced field',
          hint: 'An advanced field',
          control: { kind: 'text' },
        },
      ],
    },
  ],
};

const SECTION_WITH_REASONING: SectionModel = {
  id: 'reasoning-demo',
  title: 'Reasoning Demo',
  subtitle: 'Tests composite model+reasoning.',
  groups: [
    {
      id: 'group-model',
      title: 'Model Group',
      fields: [
        {
          key: 'MODEL_KEY',
          label: 'Model',
          hint: 'Which model to use',
          control: {
            kind: 'select',
            options: [
              { value: 'gpt-5.4-nano', label: 'gpt-5.4-nano' },
              { value: 'gpt-5.4', label: 'gpt-5.4' },
            ],
            reasoningKey: 'MODEL_REASONING_KEY',
            reasoningOptions: [
              { value: 'low', label: 'Low' },
              { value: 'medium', label: 'Medium' },
              { value: 'high', label: 'High' },
            ],
          },
        },
      ],
    },
  ],
};

const VALUES = {
  TEXT_KEY: 'hello',
  NUM_KEY: 30,
  BOOL_KEY: false,
  SEG_KEY: 'a',
  SECRET_KEY: '********',
  LIST_KEY: ['x', 'y'],
};

function renderSection(overrides: Partial<Parameters<typeof SettingsSection>[0]> = {}) {
  return render(
    <SettingsSection
      section={SECTION}
      values={VALUES}
      onChange={() => {}}
      {...overrides}
    />,
  );
}

describe('SettingsSection', () => {
  it('renders the section title as a level-2 heading', () => {
    renderSection();
    expect(screen.getByRole('heading', { level: 2, name: 'Demo Section' })).toBeInTheDocument();
  });

  it('renders group sub-card headings', () => {
    renderSection();
    expect(screen.getByRole('heading', { level: 3, name: 'Group A' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 3, name: 'Group B' })).toBeInTheDocument();
  });

  it('renders a text control bound to its value', () => {
    renderSection();
    expect(screen.getByLabelText('Text field')).toHaveValue('hello');
  });

  it('renders a number control bound to its value', () => {
    renderSection();
    expect(screen.getByRole('spinbutton', { name: 'Number field' })).toHaveValue(30);
  });

  it('renders a toggle control reflecting its value', () => {
    renderSection();
    expect(screen.getByRole('switch', { name: 'Toggle field' })).toHaveAttribute(
      'aria-checked',
      'false',
    );
  });

  it('renders a segmented control reflecting its value', () => {
    renderSection();
    expect(screen.getByRole('radio', { name: 'A' })).toHaveAttribute('aria-checked', 'true');
  });

  it('renders a secret field showing the masked value', () => {
    renderSection();
    expect(screen.getByLabelText('Secret field')).toHaveValue('********');
  });

  it('renders a list control showing each item as a pill', () => {
    renderSection();
    expect(screen.getByText('x')).toBeInTheDocument();
    expect(screen.getByText('y')).toBeInTheDocument();
  });

  it('reports a text edit via onChange with the key and value', async () => {
    const onChange = vi.fn();
    renderSection({ onChange });
    await userEvent.type(screen.getByLabelText('Text field'), '!');
    expect(onChange).toHaveBeenCalledWith('TEXT_KEY', 'hello!');
  });

  it('reports a number increment via onChange', async () => {
    const onChange = vi.fn();
    renderSection({ onChange });
    await userEvent.click(screen.getByRole('button', { name: 'Increase Number field' }));
    expect(onChange).toHaveBeenCalledWith('NUM_KEY', 31);
  });

  it('reports a toggle flip via onChange', async () => {
    const onChange = vi.fn();
    renderSection({ onChange });
    await userEvent.click(screen.getByRole('switch', { name: 'Toggle field' }));
    expect(onChange).toHaveBeenCalledWith('BOOL_KEY', true);
  });

  it('reports a new list item via onChange when Add is clicked', async () => {
    const onChange = vi.fn();
    renderSection({ onChange });
    await userEvent.type(screen.getByLabelText('List field'), 'z');
    await userEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(onChange).toHaveBeenLastCalledWith('LIST_KEY', ['x', 'y', 'z']);
  });

  it('reports a secret replacement via onChange once Replace is used', async () => {
    const onChange = vi.fn();
    renderSection({ onChange });
    await userEvent.click(screen.getByRole('button', { name: /replace/i }));
    await userEvent.type(screen.getByLabelText('Secret field'), 'z');
    expect(onChange).toHaveBeenCalledWith('SECRET_KEY', 'z');
  });

  it('shows the reindex pill for a key in reindexKeys', () => {
    renderSection({ reindexKeys: new Set(['NUM_KEY']) });
    expect(screen.getByText(/rebuilds the index on save/i)).toBeInTheDocument();
  });

  it('shows no reindex pill when no key needs one', () => {
    renderSection();
    expect(screen.queryByText(/rebuilds the index on save/i)).not.toBeInTheDocument();
  });

  it('renders groupActions in the matching card header', () => {
    renderSection({
      groupActions: {
        'group-a': <button type="button">Test connection</button>,
      },
    });
    expect(screen.getByRole('button', { name: 'Test connection' })).toBeInTheDocument();
  });

  describe('advanced disclosure', () => {
    function renderAdvanced(overrides: Partial<Parameters<typeof SettingsSection>[0]> = {}) {
      return render(
        <SettingsSection
          section={SECTION_WITH_ADVANCED}
          values={{ MAIN_FIELD: 'main-value', ADV_FIELD: 'adv-value' }}
          onChange={() => {}}
          {...overrides}
        />,
      );
    }

    it('renders the primary field outside the disclosure', () => {
      renderAdvanced();
      expect(screen.getByDisplayValue('main-value')).toBeInTheDocument();
    });

    it('renders a <details> element for the advanced section', () => {
      const { container } = renderAdvanced();
      expect(container.querySelector('details')).not.toBeNull();
    });

    it('renders the Advanced disclosure summary with the field count', () => {
      renderAdvanced();
      expect(screen.getByText(/Advanced · \d/)).toBeInTheDocument();
    });

    it('starts collapsed (no open attribute on details)', () => {
      const { container } = renderAdvanced();
      const details = container.querySelector('details');
      expect(details).not.toHaveAttribute('open');
    });

    it('passes requiresReindex to advanced field rows too', () => {
      renderAdvanced({ reindexKeys: new Set(['ADV_FIELD']) });
      expect(screen.getByText(/rebuilds the index on save/i)).toBeInTheDocument();
    });
  });

  describe('model+reasoning composite', () => {
    function renderReasoning(overrides: Partial<Parameters<typeof SettingsSection>[0]> = {}) {
      return render(
        <SettingsSection
          section={SECTION_WITH_REASONING}
          values={{ MODEL_KEY: 'gpt-5.4-nano', MODEL_REASONING_KEY: 'medium' }}
          onChange={() => {}}
          {...overrides}
        />,
      );
    }

    it('renders the model select combobox', () => {
      renderReasoning();
      expect(screen.getByRole('combobox', { name: 'Model' })).toBeInTheDocument();
    });

    it('renders the Reasoning segmented beneath the model select', () => {
      renderReasoning();
      expect(screen.getByRole('radiogroup', { name: 'Reasoning' })).toBeInTheDocument();
    });

    it('reflects the reasoningValue in the segmented', () => {
      renderReasoning();
      expect(screen.getByRole('radio', { name: 'Medium' })).toHaveAttribute('aria-checked', 'true');
    });

    it('fires onChange with the reasoningKey when a reasoning option is chosen', async () => {
      const onChange = vi.fn();
      renderReasoning({ onChange });
      await userEvent.click(screen.getByRole('radio', { name: 'High' }));
      expect(onChange).toHaveBeenCalledWith('MODEL_REASONING_KEY', 'high');
    });
  });

  describe('conditional control', () => {
    const CONDITIONAL_SECTION: SectionModel = {
      id: 'cond-demo',
      title: 'Conditional Demo',
      subtitle: 'A control whose kind depends on another field.',
      groups: [
        {
          id: 'group-cond',
          title: 'Embeddings',
          fields: [
            {
              key: 'EMBEDDING_PROVIDER',
              label: 'Embedding provider',
              hint: 'provider',
              control: {
                kind: 'segmented',
                options: [
                  { value: 'openai', label: 'OpenAI' },
                  { value: 'ollama', label: 'Ollama' },
                ],
              },
            },
            {
              key: 'EMBEDDING_MODEL',
              label: 'Embedding model',
              hint: 'model',
              control: {
                kind: 'conditional',
                on: 'EMBEDDING_PROVIDER',
                variants: {
                  openai: {
                    kind: 'select',
                    options: [
                      { value: 'text-embedding-3-small', label: 'text-embedding-3-small' },
                      { value: 'text-embedding-3-large', label: 'text-embedding-3-large' },
                    ],
                  },
                },
                fallback: { kind: 'text', mono: true },
              },
            },
          ],
        },
      ],
    };

    it('renders the embedding model as a dropdown when the provider is OpenAI', () => {
      render(
        <SettingsSection
          section={CONDITIONAL_SECTION}
          values={{
            EMBEDDING_PROVIDER: 'openai',
            EMBEDDING_MODEL: 'text-embedding-3-large',
          }}
          onChange={() => {}}
        />,
      );
      const control = screen.getByRole('combobox', { name: 'Embedding model' });
      expect(control).toHaveValue('text-embedding-3-large');
    });

    it('renders the embedding model as a free-text field when the provider is Ollama', () => {
      render(
        <SettingsSection
          section={CONDITIONAL_SECTION}
          values={{
            EMBEDDING_PROVIDER: 'ollama',
            EMBEDDING_MODEL: 'nomic-embed-text',
          }}
          onChange={() => {}}
        />,
      );
      const control = screen.getByRole('textbox', { name: 'Embedding model' });
      expect(control).toHaveValue('nomic-embed-text');
    });
  });
});

describe('SettingsSection model lists on a provider', () => {
  const MODEL_SECTION: SectionModel = {
    id: 'ocr',
    title: 'OCR',
    subtitle: 'ocr',
    groups: [
      {
        id: 'model',
        title: 'Model',
        fields: [
          {
            key: 'OCR_MODELS',
            label: 'Model fallback chain',
            hint: 'ids',
            control: { kind: 'list', claudeModels: { providerKey: 'OCR_PROVIDER', step: 'ocr' } },
          },
        ],
      },
    ],
  };

  function renderModels(provider: string, onChange = vi.fn()) {
    render(
      <SettingsSection
        section={MODEL_SECTION}
        values={{ OCR_PROVIDER: provider, OCR_MODELS: ['claude-sonnet-5-5'] }}
        catalogue={CATALOGUE}
        onChange={onChange}
      />,
    );
    return onChange;
  }

  it('on Anthropic offers the priced catalogue models with the default marked, minus those already listed', () => {
    renderModels('anthropic');
    const pick = screen.getByRole('combobox', { name: 'Model fallback chain: add a Claude model' });
    expect(within(pick).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Add a Claude model…',
      'Opus 5.5 · $4/$20',
      'Claude 3 Old',
    ]);
  });

  it('on Anthropic choosing a model adds nothing until Add is pressed, and then adds once', async () => {
    const onChange = renderModels('anthropic');
    const pick = screen.getByRole('combobox', { name: 'Model fallback chain: add a Claude model' });
    const add = screen.getByRole('button', { name: 'Model fallback chain: add the chosen Claude model' });
    expect(add).toBeDisabled();
    await userEvent.selectOptions(pick, 'claude-opus-5-5');
    expect(onChange).not.toHaveBeenCalled();
    expect(add).toBeEnabled();
    await userEvent.click(add);
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenCalledWith('OCR_MODELS', ['claude-sonnet-5-5', 'claude-opus-5-5']);
    expect(pick).toHaveValue('');
    expect(add).toBeDisabled();
  });

  it('on Anthropic keeps focus on the model dropdown after Add', async () => {
    renderModels('anthropic');
    const pick = screen.getByRole('combobox', { name: 'Model fallback chain: add a Claude model' });
    await userEvent.selectOptions(pick, 'claude-opus-5-5');
    await userEvent.click(screen.getByRole('button', { name: 'Model fallback chain: add the chosen Claude model' }));
    expect(pick).toHaveFocus();
  });

  it('on Anthropic still adds a typed id', async () => {
    const onChange = renderModels('anthropic');
    await userEvent.type(screen.getByRole('textbox', { name: 'Model fallback chain' }), 'claude-x');
    await userEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(onChange).toHaveBeenCalledWith('OCR_MODELS', ['claude-sonnet-5-5', 'claude-x']);
  });

  it('on Anthropic names each listed model, and shows a typed id as typed', () => {
    render(
      <SettingsSection
        section={MODEL_SECTION}
        values={{ OCR_PROVIDER: 'anthropic', OCR_MODELS: ['claude-sonnet-5-5', 'my-model'] }}
        catalogue={CATALOGUE}
        onChange={vi.fn()}
      />,
    );
    const items = within(screen.getByRole('list', { name: 'Model fallback chain items' })).getAllByRole('listitem');
    expect(items[0]).toHaveTextContent('Claude Sonnet 5.5');
    expect(within(items[0]!).getByText('Claude Sonnet 5.5')).toHaveAttribute('title', 'claude-sonnet-5-5');
    expect(items[1]).toHaveTextContent('my-model');
  });

  it.each(['openai', 'ollama'])('on %s offers only the typed list', (provider) => {
    renderModels(provider);
    expect(screen.queryByRole('combobox')).toBeNull();
    expect(screen.getByRole('textbox', { name: 'Model fallback chain' })).toBeInTheDocument();
  });
});

describe('SettingsSection Claude effort', () => {
  const EFFORT_SECTION: SectionModel = {
    id: 'steps',
    title: 'Steps',
    subtitle: 'steps',
    groups: [
      {
        id: 'effort',
        title: 'Effort',
        fields: [
          {
            key: 'SEARCH_JUDGE_REASONING_EFFORT',
            label: 'Judge reasoning effort',
            hint: '',
            control: effortControl('SEARCH_JUDGE_PROVIDER'),
          },
          {
            key: 'OCR_REASONING_EFFORT',
            label: 'OCR reasoning effort',
            hint: '',
            control: effortControl('OCR_PROVIDER'),
          },
        ],
      },
    ],
  };

  function effortOptions(values: SettingsDraft, label: string): HTMLElement[] {
    render(
      <SettingsSection
        section={EFFORT_SECTION}
        values={{ SEARCH_JUDGE_PROVIDER: 'anthropic', OCR_PROVIDER: 'anthropic', ...values }}
        onChange={vi.fn()}
      />,
    );
    return within(screen.getByRole('radiogroup', { name: label })).getAllByRole('radio');
  }

  it('offers thinking off on a model that can turn it off', () => {
    const options = effortOptions(
      { SEARCH_JUDGE_MODEL: 'claude-sonnet-5-5', SEARCH_JUDGE_REASONING_EFFORT: 'none' },
      'Judge reasoning effort',
    );
    expect(options.map((o) => o.textContent)).toEqual([
      'Low, thinking off', 'Low', 'Medium', 'High', 'Extra high', 'Max',
    ]);
    expect(options[0]).toHaveAttribute('aria-checked', 'true');
  });

  it('offers only the five levels on a model that cannot turn thinking off, showing a saved thinking off as Low', () => {
    const options = effortOptions(
      { SEARCH_JUDGE_MODEL: 'claude-opus-5-5', SEARCH_JUDGE_REASONING_EFFORT: 'none' },
      'Judge reasoning effort',
    );
    expect(options.map((o) => o.textContent)).toEqual(['Low', 'Medium', 'High', 'Extra high', 'Max']);
    expect(options[0]).toHaveAttribute('aria-checked', 'true');
  });

  it.each([
    [['claude-haiku-5-5-20260101', 'claude-sonnet-5'], 'Low, thinking off'],
    [['claude-sonnet-5-5', 'claude-opus-5-5'], 'Low, thinking off where supported'],
    [['claude-opus-5-5'], 'Low'],
    [[], 'Low'],
  ])('a model list %j offers %s as its lowest effort', (models, lowest) => {
    const options = effortOptions({ OCR_MODELS: models, OCR_REASONING_EFFORT: 'low' }, 'OCR reasoning effort');
    expect(options[0]).toHaveTextContent(new RegExp(`^${lowest}$`));
  });

  it('shows a saved thinking off as such on a chain where only some models can turn it off', () => {
    const options = effortOptions(
      { OCR_MODELS: ['claude-sonnet-5-5', 'claude-opus-5-5'], OCR_REASONING_EFFORT: 'none' },
      'OCR reasoning effort',
    );
    expect(options[0]).toHaveTextContent('Low, thinking off where supported');
    expect(options[0]).toHaveAttribute('aria-checked', 'true');
  });
});
