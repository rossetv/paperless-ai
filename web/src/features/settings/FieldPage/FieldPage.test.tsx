import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { FieldPage } from './FieldPage';
import { pageById } from '../fieldModel';
import type { SettingsDraft } from '../fieldModel';
import type { PageProps } from '../pageProps';

const VALUES: SettingsDraft = {
  PAPERLESS_URL: 'http://paperless.lan:8000',
  PAPERLESS_TOKEN: '********',
  PAPERLESS_PUBLIC_URL: '',
  PRE_TAG_ID: 443,
  POST_TAG_ID: 0,
  ERROR_TAG_ID: 999,
  CHUNK_SIZE: 2000,
  SEARCH_TOP_K: 10,
};

function serveTags(status: number): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(() =>
      Promise.resolve(
        new Response(
          JSON.stringify(
            status === 200
              ? [
                  { id: 443, name: 'ai-ocr', document_count: 3 },
                  { id: 552, name: 'ai-error', document_count: 1 },
                ]
              : { detail: 'Paperless did not answer.' },
          ),
          { status, headers: { 'Content-Type': 'application/json' } },
        ),
      ),
    ),
  );
}

function renderPage(id: 'paperless' | 'search', extra: Partial<PageProps> = {}) {
  const onChange = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <FieldPage
          page={pageById(id)}
          values={VALUES}
          saved={VALUES}
          onChange={onChange}
          onChangeMany={vi.fn()}
          rejected={{}}
          onReject={vi.fn()}
          reindexKeys={new Set(['CHUNK_SIZE'])}
          defaultKeys={new Set()}
          unsetKeys={new Set()}
          catalogue={undefined}
          catalogueFailed={false}
          connections={{ status: () => ({ tone: 'ok', label: 'Connected · 12 documents' }), test: vi.fn() }}
          {...extra}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { onChange };
}

afterEach(() => vi.unstubAllGlobals());

describe('FieldPage', () => {
  it('picks a tag by its name, with None for no tag and an unknown id said as such', async () => {
    serveTags(200);
    const { onChange } = renderPage('paperless');
    const toRead = await screen.findByRole('combobox', { name: 'To read' });
    await within(toRead).findByRole('option', { name: 'ai-ocr' });
    expect(toRead).toHaveValue('443');
    expect(within(toRead).getAllByRole('option').map((o) => o.textContent)).toEqual(['None', 'ai-error', 'ai-ocr']);
    expect(screen.getByRole('combobox', { name: 'Read' })).toHaveValue('0');
    expect(within(screen.getByRole('combobox', { name: 'Could not read' })).getByRole('option', { name: 'Tag 999, not in Paperless' })).toBeInTheDocument();
    await userEvent.selectOptions(toRead, 'None');
    expect(onChange).toHaveBeenCalledWith('PRE_TAG_ID', 0);
  });

  it('takes a tag as a number when Paperless cannot list its tags', async () => {
    serveTags(502);
    renderPage('paperless');
    expect(await screen.findByRole('spinbutton', { name: 'To read' })).toHaveValue(443);
  });

  it('drops a tag number refused while the list was down, once the list is back and the picker stands in its place', async () => {
    serveTags(200);
    const onReject = vi.fn();
    renderPage('paperless', { rejected: { PRE_TAG_ID: '-4' }, onReject });
    await within(await screen.findByRole('combobox', { name: 'To read' })).findByRole('option', { name: 'ai-ocr' });
    expect(onReject).toHaveBeenCalledWith('PRE_TAG_ID', null);
  });

  it('shows whether Paperless answers beside its token, and words, not an address, in the empty links field', () => {
    serveTags(200);
    renderPage('paperless');
    const connection = screen.getByRole('group', { name: 'Connection' });
    expect(within(connection).getByRole('status')).toHaveTextContent('Connected · 12 documents');
    expect(within(connection).getByRole('textbox', { name: 'Address for links' })).toHaveAttribute('placeholder', 'Same as the Paperless address');
  });

  it('folds the rarer fields under More, with their count, and marks a key that re-indexes', () => {
    serveTags(200);
    renderPage('search');
    const more = screen.getAllByText(/^More · \d+$/);
    expect(more.length).toBeGreaterThan(0);
    for (const summary of more) expect(summary.closest('details')).not.toHaveAttribute('open');
    const pieces = screen.getByRole('spinbutton', { name: 'Piece size' }).closest('[data-keys]')!;
    expect(within(pieces as HTMLElement).getByText(/re-indexes on save/i)).toBeInTheDocument();
  });

  it('names each model the page runs on, read-only, each leading to its job on the AI page', () => {
    serveTags(200);
    renderPage('search');
    const links = within(screen.getByRole('group', { name: 'AI models' })).getAllByRole('link');
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      '/settings/ai#job-planner',
      '/settings/ai#job-judge',
      '/settings/ai#job-reader',
      '/settings/ai#job-answer',
      '/settings/ai#job-index',
    ]);
    expect(screen.queryByRole('radiogroup')).toBeNull();
  });
});
