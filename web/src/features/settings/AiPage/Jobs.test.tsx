import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Jobs } from './Jobs';
import { CATALOGUE } from './__fixtures__/catalogue';
import type { PageProps } from '../pageProps';
import type { SettingsDraft } from '../fieldModel';

const VALUES: SettingsDraft = {
  OCR_PROVIDER: 'anthropic',
  OCR_MODELS: ['claude-sonnet-5-5', 'claude-opus-5-5', 'claude-3-old'],
  OCR_REASONING_EFFORT: 'medium',
  CLASSIFY_PROVIDER: 'anthropic',
  CLASSIFY_MODELS: ['claude-sonnet-5-5'],
  EMBEDDING_PROVIDER: 'openai',
  EMBEDDING_MODEL: 'text-embedding-3-small',
};

function renderJobs(open: 'ocr' | 'answer' = 'ocr') {
  const onChange = vi.fn();
  const props: PageProps = {
    values: VALUES,
    saved: VALUES,
    onChange,
    onChangeMany: vi.fn(),
    rejected: {},
    onReject: vi.fn(),
    reindexKeys: new Set(),
    defaultKeys: new Set(),
    catalogue: CATALOGUE,
    catalogueFailed: false,
    connections: { status: () => ({ tone: 'untested', label: 'Not tested yet' }), test: vi.fn() },
  };
  render(<Jobs {...props} openJobs={new Set([open])} onToggle={vi.fn()} onChoseOllama={vi.fn()} />);
  return onChange;
}

describe('Jobs', () => {
  it('sums up a job by its main model and how many backups it has, not every model', () => {
    renderJobs();
    const head = screen.getByRole('button', { name: /^Reading scans/ });
    expect(head).toHaveAccessibleName('Reading scans Anthropic Claude Sonnet 5.5 · 2 backups · Thinking medium');
  });

  it('saves a moved backup in its new place in the job’s list of models', async () => {
    const onChange = renderJobs();
    await userEvent.click(screen.getByRole('button', { name: 'Move Claude 3 Old up' }));
    expect(onChange).toHaveBeenLastCalledWith('OCR_MODELS', ['claude-sonnet-5-5', 'claude-3-old', 'claude-opus-5-5']);
  });

  it('tells the answering agent’s model it must be able to call tools, and no other job’s', () => {
    renderJobs('answer');
    expect(screen.getByText('The model must be able to call tools.')).toBeInTheDocument();
    cleanup();
    renderJobs('ocr');
    expect(screen.queryByText(/call tools/)).not.toBeInTheDocument();
  });
});
