import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act, within } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { UseMutationResult, UseQueryResult, UseMutateFunction } from '@tanstack/react-query';
import type { LibraryDocument, TaxonomyItem } from '../../../api/types';
import { ApiError, patchDocument, getDocument, getDocumentText, deleteDocument } from '../../../api/client';
import { useDocument } from '../../../api/hooks/library';
import { DocumentScreen } from './DocumentScreen';
import { RETURN_TO_RESULTS } from '../../search/useStreamingSearch';

// The save queue lives in TanStack's callback timing, so the real update hook
// runs against a mocked HTTP layer.
vi.mock('../../../api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/client')>()),
  patchDocument: vi.fn(),
  getDocument: vi.fn(),
  getDocumentText: vi.fn(),
  deleteDocument: vi.fn(),
}));

vi.mock('../../../api/hooks', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/hooks')>()),
  useCorrespondents: vi.fn(),
  useDocumentTypes: vi.fn(),
  useTags: vi.fn(),
  useCreateCorrespondent: vi.fn(),
  useCreateDocumentType: vi.fn(),
  useCreateTag: vi.fn(),
  useReclassifyDocument: vi.fn(),
  useRetranscribeDocument: vi.fn(),
  useSearch: vi.fn(),
}));

import {
  useCorrespondents,
  useDocumentTypes,
  useTags,
  useCreateCorrespondent,
  useCreateDocumentType,
  useCreateTag,
  useReclassifyDocument,
  useRetranscribeDocument,
  useSearch,
} from '../../../api/hooks';

const mockPatchDocument = patchDocument as ReturnType<typeof vi.fn>;
const mockGetDocument = getDocument as ReturnType<typeof vi.fn>;
const mockGetDocumentText = getDocumentText as ReturnType<typeof vi.fn>;
const mockUseCorrespondents = useCorrespondents as ReturnType<typeof vi.fn>;
const mockUseDocumentTypes = useDocumentTypes as ReturnType<typeof vi.fn>;
const mockUseTags = useTags as ReturnType<typeof vi.fn>;
const mockUseCreateCorrespondent = useCreateCorrespondent as ReturnType<typeof vi.fn>;
const mockUseCreateDocumentType = useCreateDocumentType as ReturnType<typeof vi.fn>;
const mockUseCreateTag = useCreateTag as ReturnType<typeof vi.fn>;
const mockUseReclassifyDocument = useReclassifyDocument as ReturnType<typeof vi.fn>;
const mockUseRetranscribeDocument = useRetranscribeDocument as ReturnType<typeof vi.fn>;
const mockDeleteDocument = deleteDocument as ReturnType<typeof vi.fn>;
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

const LIBRARY = { screen: 'library', search: '' } as const;

function makeQueryClient(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
}

/** Resolvable from the test, for a request that is still in flight. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (err: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/** Reads the document from the cache as the pages do, so a save's refetch reaches the screen. */
function LiveScreen({ role }: { role: Role }): React.ReactElement | null {
  const doc = useDocument(DOC.id);
  return doc.data ? <DocumentScreen document={doc.data} parent={LIBRARY} role={role} /> : null;
}

function renderScreen(opts: { role?: Role; queryClient?: QueryClient; live?: boolean; document?: LibraryDocument } = {}) {
  const queryClient = opts.queryClient ?? makeQueryClient();
  const role = opts.role ?? 'member';
  if (opts.live) queryClient.setQueryData(['document', DOC.id], DOC);
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        {opts.live ? (
          <LiveScreen role={role} />
        ) : (
          <DocumentScreen document={opts.document ?? DOC} parent={LIBRARY} role={role} />
        )}
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

/** The patch of each PATCH request sent so far. */
function sentPatches(): object[] {
  return mockPatchDocument.mock.calls.map((c) => c[1] as object);
}

function renameTitle(to: string): void {
  fireEvent.click(screen.getByRole('button', { name: /northwind payslip 05\/2026/i }));
  const input = screen.getByDisplayValue('Northwind Payslip 05/2026');
  fireEvent.change(input, { target: { value: to } });
  fireEvent.blur(input);
}

function openMore(): void {
  fireEvent.click(screen.getByRole('button', { name: /more actions/i }));
}

function chooseAction(name: RegExp): void {
  openMore();
  fireEvent.click(screen.getByRole('menuitem', { name }));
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
  mockPatchDocument.mockReset().mockResolvedValue(DOC);
  // The search index lags behind Paperless: a read right after a save still has the old values.
  mockGetDocument.mockReset().mockResolvedValue(DOC);
  mockUseCorrespondents.mockReturnValue(queryOk(CORRESPONDENTS));
  mockUseDocumentTypes.mockReturnValue(queryOk(DOC_TYPES));
  mockUseTags.mockReturnValue(queryOk(ALL_TAGS));
  mockUseCreateCorrespondent.mockReturnValue(createMutationStub());
  mockUseCreateDocumentType.mockReturnValue(createMutationStub());
  mockUseCreateTag.mockReturnValue(createMutationStub());
  mockUseReclassifyDocument.mockReturnValue(voidMutationStub());
  mockUseRetranscribeDocument.mockReturnValue(voidMutationStub());
  mockDeleteDocument.mockReset().mockResolvedValue(undefined);
  mockGetDocumentText.mockReset().mockResolvedValue({
    id: DOC.id,
    text: 'Payslip for May.\nNet pay for May was\n2,385.00 after tax.',
    truncated: false,
    total_chars: 55,
  });
  // Pending by default; tests that need MatchCard content override it.
  mockUseSearch.mockReturnValue(searchPendingStub());
});

describe('DocumentScreen', () => {
  it('shows the title, the page, and the details', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.getByRole('heading', { name: 'Northwind Payslip 05/2026', level: 1 })).toBeInTheDocument();
    expect(screen.getByText('#934')).toBeInTheDocument();
    expect(screen.getByText('Payslip')).toBeInTheDocument();
    expect(screen.getByText('22 May 2026')).toBeInTheDocument();
    expect(screen.getByTitle(/northwind payslip 05\/2026 pdf/i)).toBeInTheDocument();
  });

  it('puts the section headings one level below the title', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.getByRole('heading', { name: 'Details', level: 2 })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Tags', level: 2 })).toBeInTheDocument();
  });

  it('leaves the main landmark to the shared layout', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.queryByRole('main')).not.toBeInTheDocument();
  });

  it('goes back to /library when opened from the library with no filters', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.getByRole('link', { name: /back to the library/i })).toHaveAttribute('href', '/library');
  });

  it('goes back to the library with its filters', () => {
    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <DocumentScreen document={DOC} parent={{ screen: 'library', search: '?tag=12' }} role="readonly" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByRole('link', { name: /back to the library/i })).toHaveAttribute('href', '/library?tag=12');
  });

  it('goes back to the answer with its question when opened from an answer', () => {
    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <DocumentScreen document={DOC} parent={{ screen: 'search', search: '?q=invoice' }} role="readonly" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByRole('link', { name: /back to the answer/i })).toHaveAttribute('href', '/?q=invoice');
  });

  it('going back to the answer returns to the kept answer instead of searching again', () => {
    function SearchProbe(): React.ReactElement {
      return <p data-testid="search-state">{JSON.stringify(useLocation().state)}</p>;
    }
    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter initialEntries={['/document/934?q=invoice']}>
          <Routes>
            <Route
              path="/document/:id"
              element={<DocumentScreen document={DOC} parent={{ screen: 'search', search: '?q=invoice' }} role="readonly" />}
            />
            <Route path="/" element={<SearchProbe />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('link', { name: /back to the answer/i }));
    expect(screen.getByTestId('search-state')).toHaveTextContent(JSON.stringify(RETURN_TO_RESULTS));
  });

  it('offers to ask a question kept to this document', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.getByRole('link', { name: 'Ask about this' })).toHaveAttribute('href', `/?doc=${DOC.id}`);
  });

  it('Download carries the document title as the suggested filename', () => {
    renderScreen({ role: 'readonly' });
    // The "/" in 'Northwind Payslip 05/2026' is stripped.
    const link = screen.getByRole('link', { name: /^download$/i });
    expect(link.getAttribute('download')).toBe('Northwind Payslip 052026.pdf');
  });

  it('changing the title fires PATCH with the new title on blur', async () => {
    renderScreen({ role: 'member' });
    renameTitle('Renamed');
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledWith(934, { title: 'Renamed' }));
  });

  it('does not fire PATCH when the title is unchanged', async () => {
    renderScreen({ role: 'member' });
    fireEvent.click(screen.getByRole('button', { name: /northwind payslip 05\/2026/i }));
    fireEvent.blur(screen.getByDisplayValue('Northwind Payslip 05/2026'));
    await new Promise((r) => setTimeout(r, 50));
    expect(mockPatchDocument).not.toHaveBeenCalled();
  });

  it('changing the sender fires PATCH with correspondent_id', async () => {
    renderScreen({ role: 'member' });
    // Exact match, so it does not hit the title button.
    fireEvent.click(screen.getByRole('button', { name: 'Northwind' }));
    fireEvent.click(screen.getByText('Revenue.ie'));
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledWith(934, { correspondent_id: 2 }));
  });

  it('shows the new sender under the title as soon as it is picked', async () => {
    renderScreen({ role: 'member' });
    fireEvent.click(screen.getByRole('button', { name: 'Northwind' }));
    fireEvent.click(screen.getByText('Revenue.ie'));
    expect(await screen.findByRole('button', { name: 'Revenue.ie' })).toBeInTheDocument();
    // The picker and the line under the title.
    expect(screen.getAllByText('Revenue.ie')).toHaveLength(2);
  });

  it('removing a tag fires PATCH with the updated tag id list', async () => {
    renderScreen({ role: 'member' });
    fireEvent.click(screen.getByRole('button', { name: /remove ireland/i }));
    // 101 = ireland
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledWith(934, { tags: [100, 102] }));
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
    renderScreen({ role: 'member' });
    fireEvent.click(screen.getByRole('button', { name: /remove ireland/i }));
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalled());
    expect(sentPatches()[0]).toEqual({ tags: [100, 102] });
  });

  it('sends no tag patch and shows an error when a document tag cannot be resolved', async () => {
    const stale = ALL_TAGS.filter((t) => t.name !== 'payroll');
    const refetch = vi.fn().mockResolvedValue({ data: stale });
    mockUseTags.mockReturnValue({ ...queryOk(stale), refetch });
    renderScreen({ role: 'member' });
    fireEvent.click(screen.getByRole('button', { name: /remove ireland/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/tags/i);
    expect(mockPatchDocument).not.toHaveBeenCalled();
  });

  it('says the tag list could not be loaded when its refetch fails, and sends nothing', async () => {
    const stale = ALL_TAGS.filter((t) => t.name !== 'payroll');
    const refetch = vi.fn().mockResolvedValue({ data: stale, status: 'error', isError: true, error: new Error('down') });
    mockUseTags.mockReturnValue({ ...queryOk(stale), refetch });
    renderScreen({ role: 'member' });
    fireEvent.click(screen.getByRole('button', { name: /remove ireland/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/tag list/i);
    expect(mockPatchDocument).not.toHaveBeenCalled();
  });

  it('shows the document\'s own tag names while the tag list is loading or down', () => {
    mockUseTags.mockReturnValue({ data: undefined, isError: false, isPending: true, isFetching: true, refetch: vi.fn() });
    renderScreen({ role: 'member' });
    expect(screen.getByText('ireland')).toBeInTheDocument();
    expect(screen.getByText('payroll')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /remove ireland/i })).not.toBeInTheDocument();
  });

  it('explains a failed tag list and offers a retry beside the document\'s own tag names', () => {
    const refetch = vi.fn();
    mockUseTags.mockReturnValue({ data: undefined, isError: true, isFetching: false, error: new Error('down'), refetch });
    renderScreen({ role: 'member' });
    expect(screen.getByText('ireland')).toBeInTheDocument();
    expect(screen.getByText("Couldn't load tags")).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Load tags again' }));
    expect(refetch).toHaveBeenCalled();
  });

  it('says the tags could not be loaded instead of showing none, and loads them again when asked', () => {
    const refetch = vi.fn();
    mockUseTags.mockReturnValue({ data: undefined, isError: true, isFetching: false, error: new Error('down'), refetch });
    renderScreen({ role: 'member', document: { ...DOC, tags: [] } });
    expect(screen.getByText("Couldn't load tags")).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Load tags again' }));
    expect(refetch).toHaveBeenCalled();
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

  it('readonly user sees the sender and type as text, not as pickers', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.queryByRole('button', { name: 'Northwind' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Payslip' })).not.toBeInTheDocument();
  });

  it('shows "View only" pill when role is readonly', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.getByRole('status')).toHaveTextContent(/view only/i);
  });

  it('shows no "Saved" before anything has been saved', () => {
    renderScreen({ role: 'member' });
    expect(screen.getByRole('status')).not.toHaveTextContent(/saved/i);
  });

  it('admin can re-classify and delete', () => {
    renderScreen({ role: 'admin' });
    openMore();
    expect(screen.getByRole('menuitem', { name: /re-classify/i })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /^delete document/i })).toBeInTheDocument();
  });

  it('member can re-classify but not delete', () => {
    renderScreen({ role: 'member' });
    openMore();
    expect(screen.getByRole('menuitem', { name: /re-classify/i })).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: /^delete document/i })).not.toBeInTheDocument();
  });

  it('readonly user gets no actions', () => {
    renderScreen({ role: 'readonly' });
    expect(screen.queryByRole('button', { name: /more actions/i })).not.toBeInTheDocument();
  });

  it('successful delete navigates back to where the document was opened from', async () => {
    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter initialEntries={['/document/934']}>
          <Routes>
            <Route path="/document/934" element={<DocumentScreen document={DOC} parent={LIBRARY} role="admin" />} />
            <Route path="/library" element={<p>library page</p>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    openMore();
    fireEvent.click(screen.getByRole('menuitem', { name: /^delete document/i }));
    fireEvent.click(await screen.findByRole('button', { name: /^delete$/i }));
    expect(await screen.findByText('library page')).toBeInTheDocument();
    expect(mockDeleteDocument).toHaveBeenCalledWith(934, expect.anything());
  });

  it('a failed delete shows the server error in the dialog and stays on the document', async () => {
    mockDeleteDocument.mockRejectedValue(new ApiError(403, undefined, 'Admins only'));
    renderScreen({ role: 'admin' });
    openMore();
    fireEvent.click(screen.getByRole('menuitem', { name: /^delete document/i }));
    fireEvent.click(await screen.findByRole('button', { name: /^delete$/i }));
    expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent('Admins only');
    expect(screen.getByText('#934')).toBeInTheDocument();
  });

  it('re-classify confirms it was queued', async () => {
    const reclassifyMutate = vi.fn((_id: number, opts?: { onSuccess?: () => void }) => opts?.onSuccess?.());
    mockUseReclassifyDocument.mockReturnValue(
      voidMutationStub({ mutate: reclassifyMutate as unknown as UseMutateFunction<void, Error, number> }),
    );
    renderScreen({ role: 'member' });
    chooseAction(/re-classify/i);
    expect(reclassifyMutate).toHaveBeenCalledWith(934, expect.anything());
    expect(await screen.findByText(/re-classif/i, { selector: '[role="status"] *' })).toBeInTheDocument();
  });

  it('a second info toast stays for its own full time', () => {
    vi.useFakeTimers();
    try {
      const succeed = vi.fn((_id: number, opts?: { onSuccess?: () => void }) => opts?.onSuccess?.());
      const stub = voidMutationStub({ mutate: succeed as unknown as UseMutateFunction<void, Error, number> });
      mockUseReclassifyDocument.mockReturnValue(stub);
      mockUseRetranscribeDocument.mockReturnValue(stub);
      renderScreen({ role: 'member' });

      chooseAction(/re-classify/i);
      act(() => vi.advanceTimersByTime(5_000));
      chooseAction(/re-transcribe/i);
      act(() => vi.advanceTimersByTime(1_500));
      expect(screen.getByText(/re-transcription/i)).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('a failed re-transcribe shows the server error', async () => {
    const retranscribeMutate = vi.fn((_id: number, opts?: { onError?: (err: Error) => void }) =>
      opts?.onError?.(new ApiError(503, undefined, 'OCR is turned off')),
    );
    mockUseRetranscribeDocument.mockReturnValue(
      voidMutationStub({ mutate: retranscribeMutate as unknown as UseMutateFunction<void, Error, number> }),
    );
    renderScreen({ role: 'member' });
    chooseAction(/re-transcribe/i);
    expect(await screen.findByRole('alert')).toHaveTextContent('OCR is turned off');
  });

  it('re-transcribe cannot be chosen while its request runs', () => {
    const retranscribeMutate = vi.fn();
    mockUseRetranscribeDocument.mockReturnValue(
      voidMutationStub({ isPending: true, mutate: retranscribeMutate as unknown as UseMutateFunction<void, Error, number> }),
    );
    renderScreen({ role: 'member' });
    openMore();
    const item = screen.getByRole('menuitem', { name: /re-transcribe/i });
    expect(item).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(item);
    expect(retranscribeMutate).not.toHaveBeenCalled();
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

  it.each([
    { kind: 'tag', opener: /add tag/i, hook: () => mockUseCreateTag },
    { kind: 'sender', opener: 'Northwind', hook: () => mockUseCreateCorrespondent },
    { kind: 'document type', opener: 'Payslip', hook: () => mockUseCreateDocumentType },
  ])('creates no second $kind while the first create runs', ({ opener, hook }) => {
    const create = vi.fn();
    hook().mockReturnValue(
      createMutationStub({ mutate: create as unknown as UseMutateFunction<TaxonomyItem, Error, string>, isPending: true }),
    );
    renderScreen({ role: 'member' });
    fireEvent.click(screen.getByRole('button', { name: opener }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'Brand new' } });
    fireEvent.click(screen.getByRole('option', { name: /create/i }));
    expect(create).not.toHaveBeenCalled();
  });

  it('shows the passages the answer cited, without searching again', () => {
    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <DocumentScreen
            document={DOC}
            parent={{ screen: 'search', search: '?q=net+pay' }}
            role="member"
            passages={[{ text: 'Net pay for May was 2,385.00', page_hint: 1 }]}
            cite={2}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByRole('heading', { name: /cited in your answer/i })).toBeInTheDocument();
    expect(screen.getByText('Net pay for May was 2,385.00')).toBeInTheDocument();
    expect(screen.getByText('Page 1')).toBeInTheDocument();
    expect(mockUseSearch).not.toHaveBeenCalled();
  });

  it('opens the PDF at the page of the first cited passage', () => {
    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <DocumentScreen
            document={DOC}
            parent={{ screen: 'search', search: '?q=net+pay' }}
            role="member"
            passages={[{ text: 'Net pay for May', page_hint: 3 }]}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByTitle(/pdf$/i).getAttribute('src')).toMatch(/#.*\bpage=3\b/);
  });

  describe('opened from a citation', () => {
    let scrolledTo: string[];

    beforeEach(() => {
      scrolledTo = [];
      Element.prototype.scrollIntoView = function (this: Element) {
        scrolledTo.push(this.tagName);
      };
    });

    afterEach(() => {
      delete (Element.prototype as Partial<Element>).scrollIntoView;
    });

    function renderCited(passage: string): void {
      render(
        <QueryClientProvider client={makeQueryClient()}>
          <MemoryRouter>
            <DocumentScreen
              document={DOC}
              parent={{ screen: 'search', search: '?q=net+pay' }}
              role="member"
              passages={[{ text: passage, page_hint: 1 }]}
              cite={2}
            />
          </MemoryRouter>
        </QueryClientProvider>,
      );
    }

    it('scrolls to the passage marked on the page, not to the quote beside it', async () => {
      renderCited('Net pay for May was 2,385.00');
      await waitFor(() => expect(scrolledTo).toEqual(['MARK']));
      expect(document.querySelector('mark')).toHaveTextContent('Net pay for May was 2,385.00');
      // The quote stays beside the page too.
      expect(document.querySelector('blockquote')).toHaveTextContent('Net pay for May was 2,385.00');
    });

    const follows = (later: Element, earlier: Element): boolean =>
      Boolean(earlier.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING);

    it('puts the quote above the page where the details sit below it, so it is on the first screen', () => {
      renderCited('Net pay for May was 2,385.00');
      const quote = screen.getByRole('blockquote');
      expect(follows(screen.getByRole('radiogroup'), quote)).toBe(true);
    });

    it('keeps the quote with the details where they sit beside the page', () => {
      window.matchMedia = vi.fn((query: string) => ({
        matches: query.includes('1240px'),
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      })) as unknown as typeof window.matchMedia;
      try {
        renderCited('Net pay for May was 2,385.00');
        const quote = screen.getByRole('blockquote');
        expect(follows(quote, screen.getByRole('radiogroup'))).toBe(true);
        expect(follows(quote, screen.getByRole('heading', { level: 1 }))).toBe(true);
      } finally {
        // @ts-expect-error jsdom has no matchMedia of its own
        delete window.matchMedia;
      }
    });

    it('scrolls to the quote beside the page when the passage is not in the text', async () => {
      renderCited('Gross pay for June');
      await waitFor(() => expect(scrolledTo).toEqual(['BLOCKQUOTE']));
      expect(document.querySelector('mark')).toBeNull();
    });
  });

  it('says which source of the answer it is when the passages did not come along', () => {
    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <DocumentScreen document={DOC} parent={{ screen: 'search', search: '?q=net+pay' }} role="member" cite={2} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByText(/source 2 of your answer/i)).toBeInTheDocument();
  });

  it('shows no citation when opened from the library', () => {
    renderScreen({ role: 'member' });
    expect(screen.queryByText(/cited in your answer/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/of your answer/i)).not.toBeInTheDocument();
  });

  it('creating a new correspondent patches it onto the document', async () => {
    const correspondentMutate = vi.fn((
      _name: string,
      opts?: { onSuccess?: (data: TaxonomyItem) => void },
    ) => {
      opts?.onSuccess?.({ id: 50, name: 'New Corp', document_count: 0 });
    });

    mockUseCreateCorrespondent.mockReturnValue(
      createMutationStub({ mutate: correspondentMutate as unknown as UseMutateFunction<TaxonomyItem, Error, string> }),
    );

    renderScreen({ role: 'member' });

    fireEvent.click(screen.getByRole('button', { name: 'Northwind' }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'New Corp' } });
    fireEvent.click(screen.getByRole('option', { name: /create/i }));

    expect(correspondentMutate).toHaveBeenCalledWith('New Corp', expect.objectContaining({ onSuccess: expect.any(Function) }));
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledWith(934, { correspondent_id: 50 }));
  });

  it('creating a new document type patches it onto the document', async () => {
    const documentTypeMutate = vi.fn((
      _name: string,
      opts?: { onSuccess?: (data: TaxonomyItem) => void },
    ) => {
      opts?.onSuccess?.({ id: 60, name: 'New Type', document_count: 0 });
    });

    mockUseCreateDocumentType.mockReturnValue(
      createMutationStub({ mutate: documentTypeMutate as unknown as UseMutateFunction<TaxonomyItem, Error, string> }),
    );

    renderScreen({ role: 'member' });

    fireEvent.click(screen.getByRole('button', { name: 'Payslip' }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'New Type' } });
    fireEvent.click(screen.getByRole('option', { name: /create/i }));

    expect(documentTypeMutate).toHaveBeenCalledWith('New Type', expect.objectContaining({ onSuccess: expect.any(Function) }));
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledWith(934, { document_type_id: 60 }));
  });

  it('createTagThenAdd keeps a tag added since render by reading the cached document', async () => {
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

    renderScreen({ role: 'member', queryClient });
    fireEvent.click(screen.getByRole('button', { name: /add tag/i }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'alpha-tag' } });
    fireEvent.click(screen.getByRole('option', { name: /create/i }));

    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(1));
    expect(sentPatches()[0]).toEqual({ tags: [100, 101, 102, 103, 200] });
  });

  it('sends an edit made during a save once that save settles, merged with later edits', async () => {
    const first = deferred<LibraryDocument>();
    mockPatchDocument.mockReturnValueOnce(first.promise);
    renderScreen({ role: 'member' });

    renameTitle('Renamed');
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(1));

    // Two edits while the title save is in flight; the second correspondent wins.
    fireEvent.click(screen.getByRole('button', { name: 'Northwind' }));
    fireEvent.click(screen.getByText('Revenue.ie'));
    fireEvent.click(screen.getByRole('button', { name: 'Payslip' }));
    fireEvent.click(screen.getByText('Invoice'));
    expect(mockPatchDocument).toHaveBeenCalledTimes(1);

    first.resolve(DOC);
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(2));
    expect(sentPatches()[1]).toEqual({ correspondent_id: 2, document_type_id: 11 });
  });

  it('a tag edit made while another tag save is in flight keeps the first edit', async () => {
    const first = deferred<LibraryDocument>();
    mockPatchDocument.mockReturnValueOnce(first.promise);
    renderScreen({ role: 'member' });

    fireEvent.click(screen.getByRole('button', { name: /add tag/i }));
    fireEvent.click(screen.getByRole('option', { name: /new-tag/i }));
    fireEvent.click(screen.getByRole('button', { name: /remove ireland/i }));
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(1));

    first.resolve(DOC);
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(2));
    expect(sentPatches()[1]).toEqual({ tags: [100, 102, 103] });
  });

  it('a tag edit after a save keeps the tag that save added, though the index still has the old tags', async () => {
    renderScreen({ role: 'member', live: true });

    fireEvent.click(screen.getByRole('button', { name: /add tag/i }));
    fireEvent.click(screen.getByRole('option', { name: /new-tag/i }));
    expect(await screen.findByText(/^saved$/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /remove ireland/i }));
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(2));
    expect(sentPatches()[1]).toEqual({ tags: [100, 102, 103] });
  });

  it('a tag edit keeps a tag another change added while an earlier edit was pending', async () => {
    mockUseTags.mockReturnValue(queryOk([
      ...ALL_TAGS,
      { id: 104, name: 'medical', document_count: 1 },
      { id: 105, name: 'car', document_count: 1 },
    ]));
    // By the next read the index has the edit and a tag the pipeline added meanwhile.
    mockGetDocument.mockResolvedValue({ ...DOC, tags: [...DOC.tags, 'new-tag', 'medical'] });
    renderScreen({ role: 'member', live: true });

    fireEvent.click(screen.getByRole('button', { name: /add tag/i }));
    fireEvent.click(screen.getByRole('option', { name: /new-tag/i }));
    await waitFor(() => expect(mockGetDocument).toHaveBeenCalled());
    expect(await screen.findByRole('button', { name: /remove medical/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('option', { name: /car/i }));
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(2));
    expect(sentPatches()[1]).toEqual({ tags: [100, 101, 102, 103, 104, 105] });
  });

  it('shows a title another change set after the user\'s rename', async () => {
    mockGetDocument.mockResolvedValue({ ...DOC, title: 'Set by someone else' });
    renderScreen({ role: 'member', live: true });
    renameTitle('Renamed');
    expect(await screen.findByRole('button', { name: 'Edit title: Set by someone else' })).toBeInTheDocument();
  });

  it('a tag removed and added back is kept when a read shows the state in between', async () => {
    const queryClient = makeQueryClient();
    renderScreen({ role: 'member', live: true, queryClient });

    fireEvent.click(screen.getByRole('button', { name: /remove ireland/i }));
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole('button', { name: /add tag/i }));
    fireEvent.click(screen.getByRole('option', { name: /ireland/i }));
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(2));
    expect(await screen.findByText(/^saved$/i)).toBeInTheDocument();

    // The index catches up with the removal only.
    mockGetDocument.mockResolvedValue({ ...DOC, tags: ['2026', 'payroll'] });
    await act(() => queryClient.invalidateQueries({ queryKey: ['document', DOC.id] }));

    fireEvent.click(screen.getByRole('option', { name: /new-tag/i }));
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(3));
    expect(sentPatches()[2]).toEqual({ tags: [100, 102, 101, 103] });
  });

  it('a tag added and then removed again is not hidden when another change adds it later', async () => {
    mockUseTags.mockReturnValue(queryOk([
      ...ALL_TAGS,
      { id: 104, name: 'home', document_count: 1 },
      { id: 105, name: 'car', document_count: 1 },
    ]));
    const queryClient = makeQueryClient();
    renderScreen({ role: 'member', live: true, queryClient });

    fireEvent.click(screen.getByRole('button', { name: /add tag/i }));
    fireEvent.click(screen.getByRole('option', { name: /home/i }));
    expect(await screen.findByText(/^saved$/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /remove home/i }));
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(2));
    expect(sentPatches()[1]).toEqual({ tags: [100, 101, 102] });

    // The index jumps straight to the final state, then the pipeline adds the tag.
    mockGetDocument.mockResolvedValue({ ...DOC, tags: [...DOC.tags, 'home'] });
    await act(() => queryClient.invalidateQueries({ queryKey: ['document', DOC.id] }));
    expect(await screen.findByRole('button', { name: /remove home/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('option', { name: /car/i }));
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(3));
    expect(sentPatches()[2]).toEqual({ tags: [100, 101, 102, 104, 105] });
  });

  it('keeps showing a saved title while the index still has the old one', async () => {
    renderScreen({ role: 'member', live: true });
    renameTitle('Renamed');
    expect(await screen.findByText(/^saved$/i)).toBeInTheDocument();
    await waitFor(() => expect(mockGetDocument).toHaveBeenCalledTimes(2));
    expect(screen.getByRole('button', { name: 'Edit title: Renamed' })).toBeInTheDocument();
  });

  it('a tag edit made while a retry is in flight keeps the tag being retried', async () => {
    const retry = deferred<LibraryDocument>();
    mockPatchDocument.mockRejectedValueOnce(new Error('network down')).mockReturnValueOnce(retry.promise);
    renderScreen({ role: 'member' });

    fireEvent.click(screen.getByRole('button', { name: /add tag/i }));
    fireEvent.click(screen.getByRole('option', { name: /new-tag/i }));
    fireEvent.click(await screen.findByRole('button', { name: /couldn't save/i }));
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(2));

    fireEvent.click(screen.getByRole('button', { name: /remove ireland/i }));
    retry.resolve(DOC);
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(3));
    expect(sentPatches()[2]).toEqual({ tags: [100, 102, 103] });
  });

  it('an edit made after a failed save is sent together with the failed change', async () => {
    mockPatchDocument.mockRejectedValueOnce(new Error('network down'));
    renderScreen({ role: 'member' });

    renameTitle('Renamed');
    await screen.findByRole('button', { name: /couldn't save/i });
    fireEvent.click(screen.getByRole('button', { name: 'Northwind' }));
    fireEvent.click(screen.getByText('Revenue.ie'));

    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(2));
    expect(sentPatches()[1]).toEqual({ title: 'Renamed', correspondent_id: 2 });
  });

  it('sends an edit queued behind a save after the user has left the page', async () => {
    const first = deferred<LibraryDocument>();
    mockPatchDocument.mockReturnValueOnce(first.promise);
    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter initialEntries={['/document/934']}>
          <Routes>
            <Route
              path="/document/934"
              element={<DocumentScreen document={DOC} parent={LIBRARY} role="member" />}
            />
            <Route path="/library" element={<p>library page</p>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    renameTitle('Renamed');
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole('button', { name: 'Northwind' }));
    fireEvent.click(screen.getByText('Revenue.ie'));
    fireEvent.click(screen.getByRole('link', { name: /back to the library/i }));
    expect(await screen.findByText('library page')).toBeInTheDocument();

    first.resolve(DOC);
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(2));
    expect(sentPatches()[1]).toEqual({ correspondent_id: 2 });
  });

  it('retry button re-sends the failed PATCH', async () => {
    mockPatchDocument.mockRejectedValueOnce(new Error('network down'));
    renderScreen({ role: 'member' });

    renameTitle('Renamed');
    fireEvent.click(await screen.findByRole('button', { name: /couldn't save/i }));

    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(2));
    expect(sentPatches()[1]).toEqual({ title: 'Renamed' });
  });

  it('a retry sends the failed tag edit over the latest tags, keeping one added meanwhile', async () => {
    mockUseTags.mockReturnValue(queryOk([...ALL_TAGS, { id: 104, name: 'medical', document_count: 1 }]));
    mockPatchDocument.mockRejectedValueOnce(new Error('server error'));
    // Another change adds a tag while the failed save waits for its retry.
    mockGetDocument.mockResolvedValue({ ...DOC, tags: [...DOC.tags, 'medical'] });
    renderScreen({ role: 'member', live: true });

    fireEvent.click(screen.getByRole('button', { name: /add tag/i }));
    fireEvent.click(screen.getByRole('option', { name: /new-tag/i }));
    expect(await screen.findByRole('button', { name: /remove medical/i })).toBeInTheDocument();

    fireEvent.click(await screen.findByRole('button', { name: /couldn't save/i }));
    await waitFor(() => expect(mockPatchDocument).toHaveBeenCalledTimes(2));
    expect(sentPatches()[1]).toEqual({ tags: [100, 101, 102, 104, 103] });
  });
});
