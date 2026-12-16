import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ProviderSwitch } from './ProviderSwitch';
import { CATALOGUE } from './__fixtures__/catalogue';
import type { PageProps } from '../pageProps';
import type { SettingsDraft } from '../fieldModel';

/** Every job on OpenAI at its recommended models; the search index on OpenAI. */
const SAVED: SettingsDraft = {
  LLM_PROVIDER: 'openai',
  OCR_PROVIDER: 'openai',
  OCR_MODELS: ['gpt-6-luna', 'gpt-6.1-terra'],
  OCR_REASONING_EFFORT: 'low',
  CLASSIFY_PROVIDER: 'openai',
  CLASSIFY_MODELS: ['gpt-6-luna', 'gpt-6.1-terra'],
  CLASSIFY_REASONING_EFFORT: 'low',
  SEARCH_PLANNER_PROVIDER: 'openai',
  SEARCH_PLANNER_MODEL: 'gpt-6.1-terra',
  SEARCH_PLANNER_REASONING_EFFORT: 'medium',
  SEARCH_JUDGE_PROVIDER: 'openai',
  SEARCH_JUDGE_MODEL: 'gpt-6-luna',
  SEARCH_JUDGE_REASONING_EFFORT: 'low',
  SEARCH_ANSWER_PROVIDER: 'openai',
  SEARCH_ANSWER_MODEL: 'gpt-6.1-terra',
  SEARCH_ANSWER_REASONING_EFFORT: 'medium',
  EMBEDDING_PROVIDER: 'openai',
  EMBEDDING_MODEL: 'text-embedding-3-small',
  OLLAMA_BASE_URL: '',
};

/** The same, after pressing Anthropic and before saving. */
const ON_ANTHROPIC: SettingsDraft = {
  ...SAVED,
  OCR_PROVIDER: 'anthropic',
  OCR_MODELS: ['claude-sonnet-5-5'],
  CLASSIFY_PROVIDER: 'anthropic',
  CLASSIFY_MODELS: ['claude-sonnet-5-5'],
  SEARCH_PLANNER_PROVIDER: 'anthropic',
  SEARCH_PLANNER_MODEL: 'claude-sonnet-5-5',
  SEARCH_JUDGE_PROVIDER: 'anthropic',
  SEARCH_JUDGE_MODEL: 'claude-sonnet-5-5',
  SEARCH_ANSWER_PROVIDER: 'anthropic',
  SEARCH_ANSWER_MODEL: 'claude-opus-5-5',
};

function renderSwitch(values: SettingsDraft = SAVED, extra: Partial<PageProps> = {}) {
  const onChangeMany = vi.fn();
  const onChoseOllama = vi.fn();
  const props: PageProps = {
    values,
    saved: SAVED,
    onChange: vi.fn(),
    onChangeMany,
    rejected: {},
    onReject: vi.fn(),
    reindexKeys: new Set(),
    defaultKeys: new Set(),
    unsetKeys: new Set(),
    catalogue: CATALOGUE,
    catalogueFailed: false,
    connections: { status: () => ({ tone: 'untested', label: 'Not tested yet' }), test: vi.fn() },
    ...extra,
  };
  render(<ProviderSwitch {...props} onChoseOllama={onChoseOllama} />);
  return { onChangeMany, onChoseOllama };
}

function rowCells(name: string): string[] {
  const row = screen.getByRole('rowheader', { name }).closest('tr')!;
  return within(row)
    .getAllByRole('cell')
    .map((cell) => cell.textContent ?? '');
}

describe('ProviderSwitch', () => {
  it('moves every job to Anthropic in one change, with LLM_PROVIDER and without the search index', async () => {
    const { onChangeMany } = renderSwitch();
    await userEvent.click(screen.getByRole('radio', { name: 'Anthropic' }));
    expect(onChangeMany).toHaveBeenCalledTimes(1);
    const changes = onChangeMany.mock.calls[0]![0] as Record<string, string>;
    expect(changes).toMatchObject({ LLM_PROVIDER: 'anthropic', OCR_PROVIDER: 'anthropic', SEARCH_ANSWER_MODEL: 'claude-opus-5-5' });
    expect(Object.keys(changes).some((key) => key.startsWith('EMBEDDING_'))).toBe(false);
  });

  it('offers Ollama with no address, and asks for the address once it is chosen', async () => {
    const { onChangeMany, onChoseOllama } = renderSwitch();
    const ollama = screen.getByRole('radio', { name: 'Ollama' });
    expect(ollama).toBeEnabled();
    await userEvent.click(ollama);
    expect(onChangeMany).toHaveBeenCalledTimes(1);
    expect(onChoseOllama).toHaveBeenCalledTimes(1);
  });

  it('says on each provider whether its key or address is set, a cleared key as not set', () => {
    renderSwitch({ ...SAVED, OPENAI_API_KEY: '********', ANTHROPIC_API_KEY: '', OLLAMA_BASE_URL: 'http://ollama.lan:11434/v1/' });
    expect(screen.getByRole('radio', { name: 'OpenAI' })).toHaveAccessibleDescription('Cloud · Key added');
    expect(screen.getByRole('radio', { name: 'Anthropic' })).toHaveAccessibleDescription('Cloud · No key yet');
    expect(screen.getByRole('radio', { name: 'Ollama' })).toHaveAccessibleDescription('On your machine · Address set');
  });

  it('locks the switch and says why while the list of models has not loaded', () => {
    renderSwitch(SAVED, { catalogue: undefined, catalogueFailed: true });
    expect(screen.getByRole('radio', { name: 'Anthropic' })).toBeDisabled();
    expect(screen.getByText(/list of models failed to load/)).toBeInTheDocument();
  });

  it('shows no table of changes while the jobs match what is saved', () => {
    renderSwitch();
    expect(screen.queryByText('What changes for each job')).toBeNull();
  });

  it('shows no table for a change within a job, so nothing is added above it as it is edited', () => {
    renderSwitch({ ...SAVED, OCR_MODELS: ['gpt-6.1-terra', 'gpt-6-luna'] });
    expect(screen.queryByText('What changes for each job')).toBeNull();
  });

  it('lists each job now and after saving, with the price of the new model', () => {
    renderSwitch(ON_ANTHROPIC);
    expect(rowCells('Reading scans')).toEqual(['gpt-6-luna → gpt-6.1-terra', 'Claude Sonnet 5.5', '$2 / $10']);
    expect(rowCells('Writing answers')).toEqual(['gpt-6.1-terra', 'Claude Opus 5.5', '$4 / $20']);
    expect(rowCells('Search index')).toEqual(['OpenAI · text-embedding-3-small', 'Stays on OpenAI, nothing rebuilt', 'Unchanged']);
  });

  it('lists a model change that keeps the provider, and says when a price is not known', () => {
    renderSwitch({ ...ON_ANTHROPIC, SEARCH_JUDGE_MODEL: 'claude-3-old', SEARCH_PLANNER_PROVIDER: 'openai', SEARCH_PLANNER_MODEL: 'gpt-6-luna' });
    expect(rowCells('Understanding questions')).toEqual(['gpt-6.1-terra', 'gpt-6-luna', '$0.25 / $2']);
    expect(rowCells('Checking documents')[2]).toBe('Not known');
  });
});
