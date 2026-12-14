import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AiProviderCard } from './AiProviderCard';
import type { AiProviderCardProps } from './AiProviderCard';
import { CATALOGUE, DRAFT_ANTHROPIC, SAVED_MIXED, SAVED_OPENAI } from './__fixtures__/catalogue';

function renderCard(props: Partial<AiProviderCardProps> = {}) {
  const onChangeMany = vi.fn();
  const onAddAnthropicKey = vi.fn();
  render(
    <AiProviderCard
      values={SAVED_OPENAI}
      saved={SAVED_OPENAI}
      catalogue={CATALOGUE}
      ollamaAvailable={false}
      onChangeMany={onChangeMany}
      onAddAnthropicKey={onAddAnthropicKey}
      {...props}
    />,
  );
  return { onChangeMany, onAddAnthropicKey };
}

function rowCells(name: string): string[] {
  const header = screen.getByRole('rowheader', { name });
  const row = header.closest('tr')!;
  return within(row)
    .getAllByRole('cell')
    .map((cell) => cell.textContent ?? '');
}

describe('AiProviderCard', () => {
  it('pressing Anthropic puts every AI step on its defaults in one change, leaving embeddings alone', async () => {
    const { onChangeMany } = renderCard();
    await userEvent.click(screen.getByRole('radio', { name: 'Anthropic' }));
    expect(onChangeMany).toHaveBeenCalledTimes(1);
    const changes = onChangeMany.mock.calls[0]![0] as Record<string, string>;
    expect(changes).toMatchObject({
      OCR_PROVIDER: 'anthropic',
      SEARCH_ANSWER_PROVIDER: 'anthropic',
      SEARCH_ANSWER_MODEL: 'claude-opus-5-5',
    });
    expect(Object.keys(changes).some((key) => key.startsWith('EMBEDDING_'))).toBe(false);
  });

  it('selects the provider every step runs on', () => {
    renderCard();
    expect(screen.getByRole('radio', { name: 'OpenAI' })).toHaveAttribute('aria-checked', 'true');
  });

  it('shows a mixed setup with no provider selected when steps run on different providers', () => {
    renderCard({ values: SAVED_MIXED, saved: SAVED_MIXED });
    expect(screen.getByRole('radiogroup', { name: /mixed/ })).toBeInTheDocument();
    for (const radio of screen.getAllByRole('radio')) {
      expect(radio).toHaveAttribute('aria-checked', 'false');
    }
    expect(screen.getByText('Search answer').nextElementSibling).toHaveTextContent('Anthropic');
  });

  it('says the switch is locked because the provider list failed to load', () => {
    renderCard({ catalogue: undefined, catalogueFailed: true });
    expect(screen.getByRole('radio', { name: 'OpenAI' })).toBeDisabled();
    expect(screen.getByText(/provider list failed to load/)).toBeInTheDocument();
  });

  it('locks Ollama until its URL is set', () => {
    renderCard({ ollamaAvailable: false });
    expect(screen.getByRole('radio', { name: 'Ollama' })).toBeDisabled();
  });

  it('offers Ollama once its URL is set', () => {
    renderCard({ ollamaAvailable: true });
    expect(screen.getByRole('radio', { name: 'Ollama' })).toBeEnabled();
  });

  it('disables the switch until the catalogue of defaults has loaded', () => {
    renderCard({ catalogue: undefined });
    expect(screen.getByRole('radio', { name: 'Anthropic' })).toBeDisabled();
  });

  it('shows no review table while nothing is pending', () => {
    renderCard();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('reviews each step now and after saving, with the new model price', () => {
    renderCard({ values: DRAFT_ANTHROPIC });
    expect(screen.getByText(/Nothing changes until you save/)).toBeInTheDocument();
    expect(rowCells('OCR')).toEqual(['gpt-6-luna → gpt-6.1-terra', 'Claude Sonnet 5.5', '$2 / $10']);
    expect(rowCells('Search answer')).toEqual(['gpt-6.1-terra', 'Claude Opus 5.5', '$4 / $20']);
  });

  it('reviews a model change that keeps the provider', () => {
    renderCard({ values: { ...SAVED_OPENAI, SEARCH_ANSWER_MODEL: 'gpt-6-luna' } });
    expect(rowCells('Search answer')).toEqual(['gpt-6.1-terra', 'gpt-6-luna', '$0.25 / $2']);
  });

  it('shows embeddings staying where they are, with no re-embed', () => {
    renderCard({ values: DRAFT_ANTHROPIC });
    expect(rowCells('Embeddings')).toEqual([
      'OpenAI text-embedding-3-small',
      'Stays on OpenAI (no re-embed)',
      'unchanged',
    ]);
  });

  it('says a price is unknown when the catalogue has none for the model', () => {
    renderCard({ values: { ...DRAFT_ANTHROPIC, SEARCH_JUDGE_MODEL: 'claude-3-old' } });
    expect(rowCells('Relevance judge')[2]).toBe('unknown');
  });

  it('asks for the Anthropic key when a step is on Anthropic and none is saved or typed', async () => {
    const { onAddAnthropicKey } = renderCard({ values: { ...DRAFT_ANTHROPIC, ANTHROPIC_API_KEY: '' } });
    expect(screen.getByRole('status')).toHaveTextContent(/Add an Anthropic API key/);
    await userEvent.click(screen.getByRole('button', { name: 'Add Anthropic key' }));
    expect(onAddAnthropicKey).toHaveBeenCalledTimes(1);
  });

  it('does not ask for the key when one is saved', () => {
    renderCard({ values: DRAFT_ANTHROPIC });
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
  });
});
