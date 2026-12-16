import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { AiPage } from './AiPage';
import { CATALOGUE } from './__fixtures__/catalogue';
import type { PageProps } from '../pageProps';
import type { SettingsDraft } from '../fieldModel';

const VALUES: SettingsDraft = {
  OCR_PROVIDER: 'anthropic',
  OCR_MODELS: ['claude-sonnet-5-5', 'claude-opus-5-5'],
  OCR_REASONING_EFFORT: 'medium',
  CLASSIFY_PROVIDER: 'anthropic',
  CLASSIFY_MODELS: ['claude-sonnet-5-5'],
  EMBEDDING_PROVIDER: 'openai',
  EMBEDDING_MODEL: 'text-embedding-3-small',
  ANTHROPIC_API_KEY: '********',
};

function renderPage(path: string) {
  const props: PageProps = {
    values: VALUES,
    saved: VALUES,
    onChange: vi.fn(),
    onChangeMany: vi.fn(),
    rejected: {},
    onReject: vi.fn(),
    reindexKeys: new Set(),
    defaultKeys: new Set(),
    unsetKeys: new Set(),
    catalogue: CATALOGUE,
    catalogueFailed: false,
    connections: { status: () => ({ tone: 'untested', label: 'Not tested yet' }), test: vi.fn() },
  };
  const router = createMemoryRouter([{ path: '/settings/ai', element: <AiPage {...props} /> }], { initialEntries: [path] });
  render(<RouterProvider router={router} />);
  return router;
}

describe('AiPage', () => {
  it('a link to a job’s models skips the new backup’s empty picker and lands on the main model', async () => {
    const router = renderPage('/settings/ai#job-ocr');
    await userEvent.click(await screen.findByRole('button', { name: 'Add a backup' }));
    expect(screen.getByRole('combobox', { name: 'Reading scans new backup' })).toHaveValue('');
    await act(() => router.navigate('/settings/ai#setting-OCR_MODELS'));
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Reading scans model' })).toHaveFocus());
  });
});
