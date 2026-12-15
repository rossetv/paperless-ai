import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MemoryRouter, Routes, Route, Link } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { DocumentPage } from './DocumentPage';
import { ApiError } from '../api/client';
import * as client from '../api/client';

function renderAt(path: string, state?: unknown) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const utils = render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[{ pathname: new URL(path, 'http://x').pathname, search: new URL(path, 'http://x').search, state }]}>
        <Routes>
          <Route path="/document/:id" element={<DocumentPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return utils;
}

function stubDoc(): void {
  vi.spyOn(client, 'getDocument').mockResolvedValue({
    id: 42,
    title: 'A doc',
    correspondent: null,
    document_type: null,
    created: null,
    tags: [],
    page_count: null,
    paperless_url: 'https://paperless.test/documents/42/',
  });
}

describe('DocumentPage', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('fetches the document by id and renders the document title', async () => {
    stubDoc();
    renderAt('/document/42');
    await waitFor(() => expect(screen.getByText('A doc')).toBeInTheDocument());
    expect(client.getDocument).toHaveBeenCalledWith(42);
  });

  it('goes back to /library when there is no question in the URL', async () => {
    stubDoc();
    renderAt('/document/42');
    await waitFor(() => expect(screen.getByText('A doc')).toBeInTheDocument());
    expect(screen.getByRole('link', { name: /back to the library/i })).toHaveAttribute('href', '/library');
  });

  it('goes back to the answer with its question and filters, leaving the citation behind', async () => {
    stubDoc();
    renderAt('/document/42?q=invoice&tag=5&cite=2');
    await waitFor(() => expect(screen.getByText('A doc')).toBeInTheDocument());
    expect(screen.getByRole('link', { name: /back to the answer/i })).toHaveAttribute('href', '/?q=invoice&tag=5');
  });

  it('shows the passages carried by the link from the answer', async () => {
    stubDoc();
    renderAt('/document/42?q=invoice&cite=1', { passages: [{ text: 'Total due 84.20', page_hint: 2 }] });
    expect(await screen.findByText('Total due 84.20')).toBeInTheDocument();
    expect(screen.getByText('Page 2')).toBeInTheDocument();
  });

  it('keeps a way back while the document loads and when it is missing', async () => {
    vi.spyOn(client, 'getDocument').mockRejectedValue(new ApiError(404, 'not found'));
    renderAt('/document/42?q=invoice');
    expect(screen.getByRole('link', { name: /back to the answer/i })).toHaveAttribute('href', '/?q=invoice');
    await screen.findByText(/document not found/i);
    expect(screen.getByRole('link', { name: /back to the answer/i })).toHaveAttribute('href', '/?q=invoice');
  });

  it('shows a "not found" empty state on 404', async () => {
    vi.spyOn(client, 'getDocument').mockRejectedValue(new ApiError(404, 'not found'));
    renderAt('/document/42');
    await waitFor(() =>
      expect(screen.getByText(/document not found/i)).toBeInTheDocument(),
    );
  });

  it('does not fire a request when the :id is not a positive integer', async () => {
    const stub = vi.spyOn(client, 'getDocument');
    renderAt('/document/abc');
    await Promise.resolve();
    expect(stub).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(screen.getByText(/document not found/i)).toBeInTheDocument(),
    );
  });

  it('reads an id the server cannot take as a document not found', async () => {
    vi.spyOn(client, 'getDocument').mockRejectedValue(new ApiError(422, 'bad id'));
    renderAt('/document/42');
    expect(await screen.findByText(/document not found/i)).toBeInTheDocument();
  });

  it('loads the document again when asked after a failure', async () => {
    const getDocument = vi.spyOn(client, 'getDocument').mockRejectedValueOnce(new ApiError(500, 'boom'));
    getDocument.mockResolvedValue({
      id: 42,
      title: 'Back again',
      correspondent: null,
      document_type: null,
      created: null,
      tags: [],
      page_count: null,
      paperless_url: 'https://paperless.test/documents/42/',
    });
    renderAt('/document/42');
    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Back again')).toBeInTheDocument();
  });

  it('opening another cached document does not carry over an unsaved edit', async () => {
    const doc = (id: number, title: string) => ({
      id,
      title,
      correspondent: null,
      document_type: null,
      created: null,
      tags: [],
      page_count: null,
      paperless_url: `https://paperless.test/documents/${id}/`,
    });
    vi.spyOn(client, 'getDocument').mockImplementation(async (id: number) => doc(id, id === 42 ? 'First' : 'Second'));
    vi.spyOn(client, 'patchDocument').mockReturnValue(new Promise(() => {}));
    vi.spyOn(client, 'me').mockResolvedValue({
      user: {
        id: 1,
        username: 'm',
        display_name: null,
        email: null,
        role: 'member',
        status: 'active',
        created_at: '2026-01-01T00:00:00Z',
        last_login_at: null,
      },
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(['document', 7], doc(7, 'Second'));
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/document/42']}>
          <Routes>
            <Route
              path="/document/:id"
              element={
                <>
                  <DocumentPage />
                  <Link to="/document/7">next</Link>
                </>
              }
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    fireEvent.click(await screen.findByRole('button', { name: 'Edit title: First' }));
    const input = screen.getByDisplayValue('First');
    fireEvent.change(input, { target: { value: 'Renamed' } });
    fireEvent.blur(input);
    expect(screen.getByRole('button', { name: 'Edit title: Renamed' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('link', { name: 'next' }));
    expect(await screen.findByRole('button', { name: 'Edit title: Second' })).toBeInTheDocument();
  });

  it('keeps the loaded document when a later refetch fails', async () => {
    const getDocument = vi.spyOn(client, 'getDocument').mockResolvedValueOnce({
      id: 42,
      title: 'Kept doc',
      correspondent: null,
      document_type: null,
      created: null,
      tags: [],
      page_count: null,
      paperless_url: 'https://paperless.test/documents/42/',
    });
    getDocument.mockRejectedValue(new ApiError(500, 'boom'));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/document/42']}>
          <Routes>
            <Route path="/document/:id" element={<DocumentPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await screen.findByText('Kept doc');
    await qc.invalidateQueries();
    await waitFor(() => expect(getDocument).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(qc.getQueryState(['document', 42])?.status).toBe('error'));
    expect(screen.getByText('Kept doc')).toBeInTheDocument();
    expect(screen.queryByText(/could not load document/i)).not.toBeInTheDocument();
  });

  it('shows not-found when a refetch of the cached document answers 404', async () => {
    const getDocument = vi.spyOn(client, 'getDocument').mockResolvedValueOnce({
      id: 42,
      title: 'Deleted doc',
      correspondent: null,
      document_type: null,
      created: null,
      tags: [],
      page_count: null,
      paperless_url: 'https://paperless.test/documents/42/',
    });
    getDocument.mockRejectedValue(new ApiError(404, 'gone'));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/document/42']}>
          <Routes>
            <Route path="/document/:id" element={<DocumentPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await screen.findByText('Deleted doc');
    await qc.invalidateQueries();
    expect(await screen.findByText(/document not found/i)).toBeInTheDocument();
    expect(screen.queryByText('Deleted doc')).not.toBeInTheDocument();
  });

  it('shows the index-initialising screen with a retry on a 503', async () => {
    const getDocument = vi
      .spyOn(client, 'getDocument')
      .mockRejectedValueOnce(new ApiError(503, 'not ready'));
    getDocument.mockResolvedValue({
      id: 42,
      title: 'Ready doc',
      correspondent: null,
      document_type: null,
      created: null,
      tags: [],
      page_count: null,
      paperless_url: 'https://paperless.test/documents/42/',
    });
    renderAt('/document/42');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'The index is initialising.' }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/could not load document/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Search is ready/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry now' }));
    expect(await screen.findByText('Ready doc')).toBeInTheDocument();
  });

  it('shows the retry at work while the document is asked for again', async () => {
    const getDocument = vi.spyOn(client, 'getDocument').mockRejectedValueOnce(new ApiError(503, 'not ready'));
    getDocument.mockReturnValue(new Promise(() => {}));
    renderAt('/document/42');
    fireEvent.click(await screen.findByRole('button', { name: 'Retry now' }));
    await waitFor(() => expect(screen.getByRole('button', { name: /Trying again/ })).toBeDisabled());
  });
});
