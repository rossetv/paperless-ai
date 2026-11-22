import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { UseMutationResult, UseQueryResult, UseMutateFunction } from '@tanstack/react-query';
import type { LibraryDocument, TaxonomyItem } from '../../../api/types';
import { ApiError } from '../../../api/client';
import { DocumentScreen } from './DocumentScreen';

vi.mock('../../../api/hooks', () => ({
  useUpdateDocument: vi.fn(),
  useCorrespondents: vi.fn(),
  useDocumentTypes: vi.fn(),
  useTags: vi.fn(),
  useCreateCorrespondent: vi.fn(),
  useCreateDocumentType: vi.fn(),
  useCreateTag: vi.fn(),
  useReclassifyDocument: vi.fn(),
  useRetranscribeDocument: vi.fn(),
  useDeleteDocument: vi.fn(),
  useSearch: vi.fn(),
}));

import {
  useUpdateDocument,
  useCorrespondents,
  useDocumentTypes,
  useTags,
  useCreateCorrespondent,
  useCreateDocumentType,
  useCreateTag,
  useReclassifyDocument,
  useRetranscribeDocument,
  useDeleteDocument,
  useSearch,
} from '../../../api/hooks';

const mockUseUpdateDocument = useUpdateDocument as ReturnType<typeof vi.fn>;
const mockUseCorrespondents = useCorrespondents as ReturnType<typeof vi.fn>;
const mockUseDocumentTypes = useDocumentTypes as ReturnType<typeof vi.fn>;
const mockUseTags = useTags as ReturnType<typeof vi.fn>;
const mockUseCreateCorrespondent = useCreateCorrespondent as ReturnType<typeof vi.fn>;
const mockUseCreateDocumentType = useCreateDocumentType as ReturnType<typeof vi.fn>;
const mockUseCreateTag = useCreateTag as ReturnType<typeof vi.fn>;
const mockUseReclassifyDocument = useReclassifyDocument as ReturnType<typeof vi.fn>;
const mockUseRetranscribeDocument = useRetranscribeDocument as ReturnType<typeof vi.fn>;
const mockUseDeleteDocument = useDeleteDocument as ReturnType<typeof vi.fn>;
const mockUseSearch = useSearch as ReturnType<typeof vi.fn>;

const DOC: LibraryDocument = {
  id: 934,
  title: 'Northwind Payslip 05/2026',
  correspondent: 'Northwind',
  document_type: 'Payslip',
  created: '2026-05-22',
  tags: ['2026', 'ireland', 'payroll'],
  page_count: 1,
  paperless_url: 'https://p.example/documents/934/',
};

const CORRESPONDENTS: TaxonomyItem[] = [
  { id: 1, name: 'Northwind', document_count: 87 },
  { id: 2, name: 'Revenue.ie', document_count: 14 },
];

const DOC_TYPES: TaxonomyItem[] = [
  { id: 10, name: 'Payslip', document_count: 30 },
  { id: 11, name: 'Invoice', document_count: 12 },
];

const ALL_TAGS: TaxonomyItem[] = [
  { id: 100, name: '2026', document_count: 50 },
  { id: 101, name: 'ireland', document_count: 20 },
  { id: 102, name: 'payroll', document_count: 30 },
  { id: 103, name: 'new-tag', document_count: 0 },
];

function mutationStub(
  overrides: Partial<UseMutationResult<LibraryDocument, Error, { id: number; patch: object }>> = {},
): UseMutationResult<LibraryDocument, Error, { id: number; patch: object }> {
  return {
    mutate: vi.fn(),
    mutateAsync: vi.fn(),
    data: undefined,
    error: null,
    isPending: false,
    isSuccess: false,
    isError: false,
    isIdle: true,
    status: 'idle',
    reset: vi.fn(),
    context: undefined,
    failureCount: 0,
    failureReason: null,
    isPaused: false,
    submittedAt: 0,
    variables: undefined,
    ...overrides,
  } as unknown as UseMutationResult<LibraryDocument, Error, { id: number; patch: object }>;
}

function voidMutationStub(
  overrides: Partial<UseMutationResult<void, Error, number>> = {},
): UseMutationResult<void, Error, number> {
  return {
    mutate: vi.fn(),
    mutateAsync: vi.fn(),
    data: undefined,
    error: null,
    isPending: false,
    isSuccess: false,
    isError: false,
    isIdle: true,
    status: 'idle',
    reset: vi.fn(),
    context: undefined,
    failureCount: 0,
    failureReason: null,
    isPaused: false,
    submittedAt: 0,
    variables: undefined,
    ...overrides,
  } as unknown as UseMutationResult<void, Error, number>;
}

function createMutationStub(
  overrides: Partial<UseMutationResult<TaxonomyItem, Error, string>> = {},
): UseMutationResult<TaxonomyItem, Error, string> {
  return {
    mutate: vi.fn(),
    mutateAsync: vi.fn(),
    data: undefined,
    error: null,
    isPending: false,
    isSuccess: false,
    isError: false,
    isIdle: true,
    status: 'idle',
    reset: vi.fn(),
    context: undefined,
    failureCount: 0,
    failureReason: null,
    isPaused: false,
    submittedAt: 0,
    variables: undefined,
    ...overrides,
  } as unknown as UseMutationResult<TaxonomyItem, Error, string>;
}

function queryOk<T>(data: T): UseQueryResult<T, Error> {
  return {
    data,
    error: null,
    isLoading: false,
    isPending: false,
    isError: false,
    isSuccess: true,
    status: 'success',
  } as UseQueryResult<T, Error>;
}

type Role = 'admin' | 'member' | 'readonly';

function makeQueryClient(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
}

function renderScreen(
  opts: { role?: Role; mutate?: ReturnType<typeof vi.fn>; queryClient?: QueryClient } = {},
) {
  const mutate = opts.mutate ?? vi.fn();
  // vitest types vi.fn() as a generic Mock that does not assign to
  // react-query's narrowly typed mutate; cast to the expected signature.
  mockUseUpdateDocument.mockReturnValue(
    mutationStub({
      mutate: mutate as unknown as UseMutateFunction<
        LibraryDocument,
        Error,
        { id: number; patch: object }
      >,
    }),
  );

  return {
    mutate,
    ...render(
      <QueryClientProvider client={opts.queryClient ?? makeQueryClient()}>
        <MemoryRouter>
          <DocumentScreen
            document={DOC}
            parent="library"
            parentSearch=""
            role={opts.role ?? 'member'}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  };
}

function searchPendingStub(): UseQueryResult<never, Error> {
  return {
    data: undefined,
    error: null,
    isLoading: true,
    isPending: true,
    isFetching: true,
    isError: false,
    isSuccess: false,
    status: 'pending',
  } as unknown as UseQueryResult<never, Error>;
}

beforeEach(() => {
  mockUseCorrespondents.mockReturnValue(queryOk(CORRESPONDENTS));
  mockUseDocumentTypes.mockReturnValue(queryOk(DOC_TYPES));
  mockUseTags.mockReturnValue(queryOk(ALL_TAGS));
  mockUseCreateCorrespondent.mockReturnValue(createMutationStub());
  mockUseCreateDocumentType.mockReturnValue(createMutationStub());
  mockUseCreateTag.mockReturnValue(createMutationStub());
  mockUseReclassifyDocument.mockReturnValue(voidMutationStub());
  mockUseRetranscribeDocument.mockReturnValue(voidMutationStub());
  mockUseDeleteDocument.mockReturnValue(voidMutationStub());
  // Pending by default; tests that need MatchCard content override it.
  mockUseSearch.mockReturnValue(searchPendingStub());
});

describe('DocumentScreen', () => {
  it('renders the title, submeta, PDF viewer, and details card', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.getByRole('heading', { name: 'Northwind Payslip 05/2026' })).toBeInTheDocument();
    expect(screen.getByText(/#934/)).toBeInTheDocument();
    expect(screen.getByText(/1 page/i)).toBeInTheDocument();
    expect(screen.getByText('Northwind')).toBeInTheDocument();
    expect(screen.getByText('Payslip')).toBeInTheDocument();
    expect(screen.getByText('22 May 2026')).toBeInTheDocument();
    expect(screen.getByTitle(/northwind payslip 05\/2026 pdf/i)).toBeInTheDocument();
  });

  it('breadcrumb says "Library" linking to /library when parent is library and no parent search', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.getByRole('link', { name: /library/i })).toHaveAttribute('href', '/library');
  });

  it('breadcrumb preserves parent search-string for library', () => {
    const mutate = vi.fn();
    mockUseUpdateDocument.mockReturnValue(mutationStub({ mutate }));
    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <DocumentScreen document={DOC} parent="library" parentSearch="?tag=12" role="readonly" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByRole('link', { name: /library/i })).toHaveAttribute('href', '/library?tag=12');
  });

  it('breadcrumb says "Search results" linking to / with the query string when parent is search', () => {
    const mutate = vi.fn();
    mockUseUpdateDocument.mockReturnValue(mutationStub({ mutate }));
    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <DocumentScreen document={DOC} parent="search" parentSearch="?q=invoice" role="readonly" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByRole('link', { name: /search results/i })).toHaveAttribute('href', '/?q=invoice');
  });

  it('Download anchor carries the document title as the suggested filename', () => {
    renderScreen({ role: 'readonly' });
    // The "/" in 'Northwind Payslip 05/2026' is stripped.
    const link = screen.getByRole('link', { name: /^download$/i });
    expect(link.getAttribute('download')).toBe('Northwind Payslip 052026.pdf');
  });

  it('changing the title fires PATCH with the new title on blur', async () => {
    const mutate = vi.fn();
    renderScreen({ role: 'member', mutate });
    fireEvent.click(screen.getByRole('button', { name: /northwind payslip 05\/2026/i }));
    const input = screen.getByDisplayValue('Northwind Payslip 05/2026');
    fireEvent.change(input, { target: { value: 'Renamed' } });
    fireEvent.blur(input);
    await waitFor(() =>
      expect(mutate).toHaveBeenCalledWith({ id: 934, patch: { title: 'Renamed' } }, expect.anything()),
    );
  });

  it('does not fire PATCH when the title is unchanged', async () => {
    const mutate = vi.fn();
    renderScreen({ role: 'member', mutate });
    fireEvent.click(screen.getByRole('button', { name: /northwind payslip 05\/2026/i }));
    fireEvent.blur(screen.getByDisplayValue('Northwind Payslip 05/2026'));
    await new Promise((r) => setTimeout(r, 50));
    expect(mutate).not.toHaveBeenCalled();
  });

  it('changing the correspondent fires PATCH with correspondent_id', async () => {
    const mutate = vi.fn();
    renderScreen({ role: 'member', mutate });
    // Exact match, so it does not hit the title button.
    fireEvent.click(screen.getByRole('button', { name: 'Northwind' }));
    fireEvent.click(screen.getByText('Revenue.ie'));
    await waitFor(() =>
      expect(mutate).toHaveBeenCalledWith({ id: 934, patch: { correspondent_id: 2 } }, expect.anything()),
    );
  });

  it('removing a tag fires PATCH with the updated tag id list', async () => {
    const mutate = vi.fn();
    renderScreen({ role: 'member', mutate });
    fireEvent.click(screen.getByRole('button', { name: /remove ireland/i }));
    await waitFor(() => expect(mutate).toHaveBeenCalled());
    const call = mutate.mock.calls[0]?.[0] as { id: number; patch: { tags: number[] } };
    expect(call.id).toBe(934);
    expect(call.patch.tags).not.toContain(101); // 101 = ireland
  });

  it('does not offer tag editing before the tag list has loaded', () => {
    mockUseTags.mockReturnValue({ ...queryOk(undefined), isPending: true, isSuccess: false, status: 'pending' });
    renderScreen({ role: 'member' });
    expect(screen.queryByRole('button', { name: /add tag/i })).not.toBeInTheDocument();
  });

  it('refetches a stale tag list so a tag missing from it is not dropped', async () => {
    const stale = ALL_TAGS.filter((t) => t.name !== 'payroll');
    const refetch = vi.fn().mockResolvedValue({ data: ALL_TAGS });
    mockUseTags.mockReturnValue({ ...queryOk(stale), refetch });
    const mutate = vi.fn();
    renderScreen({ role: 'member', mutate });
    fireEvent.click(screen.getByRole('button', { name: /remove ireland/i }));
    await waitFor(() => expect(mutate).toHaveBeenCalled());
    const call = mutate.mock.calls[0]?.[0] as { patch: { tags: number[] } };
    expect(call.patch.tags).toEqual([100, 102]);
  });

  it('sends no tag patch and shows an error when a document tag cannot be resolved', async () => {
    const stale = ALL_TAGS.filter((t) => t.name !== 'payroll');
    const refetch = vi.fn().mockResolvedValue({ data: stale });
    mockUseTags.mockReturnValue({ ...queryOk(stale), refetch });
    const mutate = vi.fn();
    renderScreen({ role: 'member', mutate });
    fireEvent.click(screen.getByRole('button', { name: /remove ireland/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/tags/i);
    expect(mutate).not.toHaveBeenCalled();
  });

  it('readonly user sees no edit affordances on the title', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.getByRole('heading', { name: 'Northwind Payslip 05/2026' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /northwind payslip 05\/2026/i })).not.toBeInTheDocument();
  });

  it('readonly user sees no "Add tag" button', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.queryByRole('button', { name: /add tag/i })).not.toBeInTheDocument();
  });

  it('readonly user sees no × tag remove buttons', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.queryByRole('button', { name: /remove/i })).not.toBeInTheDocument();
  });

  it('shows "View only" pill when role is readonly', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.getByRole('status')).toHaveTextContent(/view only/i);
  });

  it('shows "Saved" status pill when role is member and mutation is idle', () => {
    renderScreen({ role: 'member' });
    expect(screen.getByRole('status')).toHaveTextContent(/saved/i);
  });

  it('admin role sees ActionsCard with Delete button', () => {
    renderScreen({ role: 'admin' });
    expect(screen.getByRole('button', { name: /re-classify/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^delete document/i })).toBeInTheDocument();
  });

  it('member role sees ActionsCard without Delete button', () => {
    renderScreen({ role: 'member' });
    expect(screen.getByRole('button', { name: /re-classify/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^delete document/i })).not.toBeInTheDocument();
  });

  it('readonly role does NOT see ActionsCard', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.queryByRole('button', { name: /re-classify/i })).not.toBeInTheDocument();
  });

  it('successful delete navigates back to the breadcrumb target', async () => {
    // Captured so the test can complete the delete without a network call.
    let capturedOnSuccess: (() => void) | undefined;

    const deleteMutate = (vi.fn((
      _id: number,
      opts?: { onSuccess?: (data: void, vars: number, ctx: unknown) => void },
    ) => {
      if (opts?.onSuccess) {
        capturedOnSuccess = () => opts.onSuccess!(undefined, 0, undefined);
      }
    }) as unknown) as UseMutateFunction<void, Error, number>;

    mockUseDeleteDocument.mockReturnValue(voidMutationStub({ mutate: deleteMutate }));

    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter initialEntries={['/document/934']}>
          <Routes>
            <Route
              path="/document/934"
              element={<DocumentScreen document={DOC} parent="library" parentSearch="" role="admin" />}
            />
            <Route path="/library" element={<p>library page</p>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    fireEvent.click(screen.getByRole('button', { name: /^delete document/i }));
    fireEvent.click(await screen.findByRole('button', { name: /^delete$/i }));
    expect(deleteMutate).toHaveBeenCalledWith(934, expect.objectContaining({ onSuccess: expect.any(Function) }));

    act(() => capturedOnSuccess?.());
    expect(await screen.findByText('library page')).toBeInTheDocument();
  });

  it('a failed delete shows the server error and stays on the document', async () => {
    const deleteMutate = vi.fn((_id: number, opts?: { onError?: (err: Error) => void }) => {
      opts?.onError?.(new ApiError(403, undefined, 'Admins only'));
    });
    mockUseDeleteDocument.mockReturnValue(
      voidMutationStub({ mutate: deleteMutate as unknown as UseMutateFunction<void, Error, number> }),
    );
    renderScreen({ role: 'admin' });
    fireEvent.click(screen.getByRole('button', { name: /^delete document/i }));
    fireEvent.click(await screen.findByRole('button', { name: /^delete$/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Admins only');
    expect(screen.getByText(/#934/)).toBeInTheDocument();
  });

  it('re-classify confirms it was queued', async () => {
    const reclassifyMutate = vi.fn((_id: number, opts?: { onSuccess?: () => void }) => opts?.onSuccess?.());
    mockUseReclassifyDocument.mockReturnValue(
      voidMutationStub({ mutate: reclassifyMutate as unknown as UseMutateFunction<void, Error, number> }),
    );
    renderScreen({ role: 'member' });
    fireEvent.click(screen.getByRole('button', { name: /re-classify/i }));
    expect(reclassifyMutate).toHaveBeenCalledWith(934, expect.anything());
    expect(await screen.findByText(/re-classif/i, { selector: '[role="status"] *' })).toBeInTheDocument();
  });

  it('a failed re-transcribe shows the server error', async () => {
    const retranscribeMutate = vi.fn((_id: number, opts?: { onError?: (err: Error) => void }) =>
      opts?.onError?.(new ApiError(503, undefined, 'OCR is turned off')),
    );
    mockUseRetranscribeDocument.mockReturnValue(
      voidMutationStub({ mutate: retranscribeMutate as unknown as UseMutateFunction<void, Error, number> }),
    );
    renderScreen({ role: 'member' });
    fireEvent.click(screen.getByRole('button', { name: /re-transcribe/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent('OCR is turned off');
  });

  it('re-transcribe is disabled while its request runs', () => {
    mockUseRetranscribeDocument.mockReturnValue(voidMutationStub({ isPending: true }));
    renderScreen({ role: 'member' });
    expect(screen.getByRole('button', { name: /re-transcribe/i })).toBeDisabled();
  });

  it('a failed tag create shows the error', async () => {
    const tagMutate = vi.fn((_name: string, opts?: { onError?: (err: Error) => void }) =>
      opts?.onError?.(new Error('network down')),
    );
    mockUseCreateTag.mockReturnValue(
      createMutationStub({ mutate: tagMutate as unknown as UseMutateFunction<TaxonomyItem, Error, string> }),
    );
    renderScreen({ role: 'member' });
    fireEvent.click(screen.getByRole('button', { name: /add tag/i }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'alpha-tag' } });
    fireEvent.click(screen.getByRole('option', { name: /create/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/tag/i);
  });

  it('renders MatchCard at the top of the sidebar when parent is search', () => {
    const mutate = vi.fn();
    mockUseUpdateDocument.mockReturnValue(mutationStub({ mutate }));
    mockUseSearch.mockReturnValue(queryOk({
      answer: '…',
      sources: [
        {
          document_id: 934,
          title: 'Northwind Payslip 05/2026',
          snippet: 'payslip **ireland**',
          score: 0.85,
          correspondent: 'Northwind',
          document_type: 'Payslip',
          created: '2026-05-22',
          paperless_url: 'https://p.example/documents/934/',
          tags: [],
        },
      ],
      plan: { specs: [] },
      stats: { llm_calls: 0, latency_ms: 0, refined: false },
    }));
    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <DocumentScreen
            document={DOC}
            parent="search"
            parentSearch="?q=invoice"
            role="member"
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByText(/source 1 of 1/i)).toBeInTheDocument();
    expect(screen.getByText(/0\.85/)).toBeInTheDocument();
  });

  it('omits MatchCard when parent is library', () => {
    const mutate = vi.fn();
    mockUseUpdateDocument.mockReturnValue(mutationStub({ mutate }));
    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <DocumentScreen
            document={DOC}
            parent="library"
            parentSearch=""
            role="member"
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.queryByText(/source \d+ of \d+/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/didn't appear in the results/i)).not.toBeInTheDocument();
  });

  it('creating a new correspondent patches it onto the document', async () => {
    const updateMutate = vi.fn();
    const correspondentMutate = vi.fn((
      _name: string,
      opts?: { onSuccess?: (data: TaxonomyItem) => void },
    ) => {
      opts?.onSuccess?.({ id: 50, name: 'New Corp', document_count: 0 });
    });

    mockUseUpdateDocument.mockReturnValue(mutationStub({ mutate: updateMutate }));
    mockUseCreateCorrespondent.mockReturnValue(
      createMutationStub({ mutate: correspondentMutate as unknown as UseMutateFunction<TaxonomyItem, Error, string> }),
    );

    renderScreen({ role: 'member', mutate: updateMutate });

    fireEvent.click(screen.getByRole('button', { name: 'Northwind' }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'New Corp' } });
    fireEvent.click(screen.getByRole('option', { name: /create/i }));

    expect(correspondentMutate).toHaveBeenCalledWith('New Corp', expect.objectContaining({ onSuccess: expect.any(Function) }));
    expect(updateMutate).toHaveBeenCalledWith({ id: 934, patch: { correspondent_id: 50 } }, expect.anything());
  });

  it('creating a new document type patches it onto the document', async () => {
    const updateMutate = vi.fn();
    const documentTypeMutate = vi.fn((
      _name: string,
      opts?: { onSuccess?: (data: TaxonomyItem) => void },
    ) => {
      opts?.onSuccess?.({ id: 60, name: 'New Type', document_count: 0 });
    });

    mockUseUpdateDocument.mockReturnValue(mutationStub({ mutate: updateMutate }));
    mockUseCreateDocumentType.mockReturnValue(
      createMutationStub({ mutate: documentTypeMutate as unknown as UseMutateFunction<TaxonomyItem, Error, string> }),
    );

    renderScreen({ role: 'member', mutate: updateMutate });

    fireEvent.click(screen.getByRole('button', { name: 'Payslip' }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'New Type' } });
    fireEvent.click(screen.getByRole('option', { name: /create/i }));

    expect(documentTypeMutate).toHaveBeenCalledWith('New Type', expect.objectContaining({ onSuccess: expect.any(Function) }));
    expect(updateMutate).toHaveBeenCalledWith({ id: 934, patch: { document_type_id: 60 } }, expect.anything());
  });

  it('createTagThenAdd keeps a tag added since render by reading the cached document', () => {
    const updateMutate = vi.fn();
    const tagMutate = vi.fn(
      (name: string, opts?: { onSuccess?: (data: TaxonomyItem) => void }) => {
        opts?.onSuccess?.({ id: 200, name, document_count: 0 });
      },
    );
    mockUseCreateTag.mockReturnValue(
      createMutationStub({ mutate: tagMutate as unknown as UseMutateFunction<TaxonomyItem, Error, string> }),
    );
    // An earlier create already landed: the cache is newer than the rendered prop.
    const queryClient = makeQueryClient();
    queryClient.setQueryData(['document', DOC.id], { ...DOC, tags: [...DOC.tags, 'new-tag'] });

    renderScreen({ role: 'member', mutate: updateMutate, queryClient });
    fireEvent.click(screen.getByRole('button', { name: /add tag/i }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'alpha-tag' } });
    fireEvent.click(screen.getByRole('option', { name: /create/i }));

    expect(updateMutate).toHaveBeenCalledTimes(1);
    const call = updateMutate.mock.calls[0]?.[0] as { id: number; patch: { tags: number[] } };
    expect(call.patch.tags).toEqual([100, 101, 102, 103, 200]);
  });

  it('sends an edit made during a save once that save settles, merged with later edits', async () => {
    type Opts = { onSuccess?: (doc: LibraryDocument) => void; onSettled?: () => void };
    const calls: { args: { id: number; patch: object }; opts?: Opts }[] = [];
    const mutate = vi.fn((args: { id: number; patch: object }, opts?: Opts) => {
      calls.push({ args, ...(opts ? { opts } : {}) });
    });
    renderScreen({ role: 'member', mutate });

    fireEvent.click(screen.getByRole('button', { name: /northwind payslip 05\/2026/i }));
    const input = screen.getByDisplayValue('Northwind Payslip 05/2026');
    fireEvent.change(input, { target: { value: 'Renamed' } });
    fireEvent.blur(input);
    expect(mutate).toHaveBeenCalledTimes(1);

    // Two edits while the title save is in flight; the second correspondent wins.
    fireEvent.click(screen.getByRole('button', { name: 'Northwind' }));
    fireEvent.click(screen.getByText('Revenue.ie'));
    fireEvent.click(screen.getByRole('button', { name: 'Payslip' }));
    fireEvent.click(screen.getByText('Invoice'));
    expect(mutate).toHaveBeenCalledTimes(1);

    act(() => {
      calls[0]?.opts?.onSuccess?.({ ...DOC, title: 'Renamed' });
      calls[0]?.opts?.onSettled?.();
    });
    expect(mutate).toHaveBeenCalledTimes(2);
    expect(calls[1]?.args).toEqual({ id: 934, patch: { correspondent_id: 2, document_type_id: 11 } });
  });

  it('a tag edit made while another tag save is in flight keeps the first edit', () => {
    type Opts = { onSuccess?: (doc: LibraryDocument) => void; onSettled?: () => void };
    const calls: { args: { id: number; patch: { tags?: number[] } }; opts?: Opts }[] = [];
    const mutate = vi.fn((args: { id: number; patch: { tags?: number[] } }, opts?: Opts) => {
      calls.push({ args, ...(opts ? { opts } : {}) });
    });
    renderScreen({ role: 'member', mutate });

    fireEvent.click(screen.getByRole('button', { name: /add tag/i }));
    fireEvent.click(screen.getByRole('option', { name: /new-tag/i }));
    fireEvent.click(screen.getByRole('button', { name: /remove ireland/i }));
    expect(mutate).toHaveBeenCalledTimes(1);

    act(() => {
      calls[0]?.opts?.onSuccess?.({ ...DOC, tags: [...DOC.tags, 'new-tag'] });
      calls[0]?.opts?.onSettled?.();
    });
    expect(calls[1]?.args.patch.tags).toEqual([100, 102, 103]);
  });

  it('retry button re-fires the last attempted PATCH with the same args', async () => {
    const mutate = vi.fn();
    mockUseUpdateDocument.mockReturnValue(mutationStub({ mutate }));

    const { rerender } = render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <DocumentScreen document={DOC} parent="library" parentSearch="" role="member" />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    fireEvent.click(screen.getByRole('button', { name: /northwind payslip 05\/2026/i }));
    const input = screen.getByDisplayValue('Northwind Payslip 05/2026');
    fireEvent.change(input, { target: { value: 'Renamed' } });
    fireEvent.blur(input);

    await waitFor(() => expect(mutate).toHaveBeenCalledTimes(1));
    const firstCallArgs = mutate.mock.calls[0]![0] as { id: number; patch: object };
    expect(firstCallArgs).toMatchObject({ id: 934, patch: { title: 'Renamed' } });

    // Re-render in the error state so the retry button appears.
    mockUseUpdateDocument.mockReturnValue(mutationStub({ mutate, isError: true, isIdle: false, status: 'error' }));
    rerender(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <DocumentScreen document={DOC} parent="library" parentSearch="" role="member" />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const retryBtn = screen.getByRole('button', { name: /couldn't save/i });
    fireEvent.click(retryBtn);

    await waitFor(() => expect(mutate).toHaveBeenCalledTimes(2));
    const secondCallArgs = mutate.mock.calls[1]![0] as { id: number; patch: object };
    expect(secondCallArgs).toEqual(firstCallArgs);
  });
});
