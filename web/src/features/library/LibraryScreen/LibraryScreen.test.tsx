import React from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';
import { MemoryRouter, Routes, Route, useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import { LibraryScreen } from './LibraryScreen';
import { ApiError } from '../../../api/client';
import type { DocumentsResponse, LibraryDocument } from '../../../api/types';
import type { FacetEntry } from '../LibraryFilters/facets';

vi.mock('../../../api/hooks', () => ({
  useDocuments: vi.fn(),
  useFacets: vi.fn(),
  useStats: vi.fn(),
}));

import { useDocuments, useFacets, useStats } from '../../../api/hooks';

const mockUseDocuments = useDocuments as ReturnType<typeof vi.fn>;
const mockUseFacets = useFacets as ReturnType<typeof vi.fn>;
const mockUseStats = useStats as ReturnType<typeof vi.fn>;

function makeDoc(id: number, title: string, over: Partial<LibraryDocument> = {}): LibraryDocument {
  return {
    id,
    title,
    correspondent: 'Brightwave Energy',
    document_type: 'Bills',
    created: '2026-12-04',
    tags: [],
    page_count: 2,
    paperless_url: `https://paperless.test/documents/${id}/`,
    ...over,
  };
}

function page(documents: LibraryDocument[], total = documents.length): DocumentsResponse {
  return { documents, total, page: 1, page_size: 24 };
}

function documentsResult(data: DocumentsResponse | undefined, flags: { isLoading?: boolean; isError?: boolean } = {}) {
  return { data, isLoading: flags.isLoading ?? false, isError: flags.isError ?? false, isPlaceholderData: false };
}

function entry(kind: string, id: number, name: string, count?: number): FacetEntry {
  return { kind, id, name, ...(count === undefined ? {} : { count }) };
}

function facetsResult(over: { correspondents?: FacetEntry[]; document_types?: FacetEntry[]; tags?: FacetEntry[] } = {}) {
  return {
    data: { correspondents: [], document_types: [], tags: [], earliest: null, latest: null, ...over },
    isLoading: false,
    isError: false,
  };
}

function LocationProbe() {
  const loc = useLocation();
  return (
    <span data-testid="location-probe" style={{ display: 'none' }}>
      {loc.pathname}
      {loc.search}
    </span>
  );
}

function NavTypeProbe() {
  return <span data-testid="nav-type">{useNavigationType()}</span>;
}

function renderScreen(initialEntry = '/library') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="*" element={<LibraryScreen />} />
      </Routes>
      <LocationProbe />
      <NavTypeProbe />
    </MemoryRouter>,
  );
}

const url = () => screen.getByTestId('location-probe').textContent;
const lastQuery = () => mockUseDocuments.mock.calls.at(-1)![0];

beforeEach(() => {
  mockUseDocuments.mockReset();
  mockUseFacets.mockReset();
  mockUseStats.mockReset();
  mockUseFacets.mockReturnValue(facetsResult());
  mockUseStats.mockReturnValue({ data: { document_count: 22 } });
});

describe('LibraryScreen', () => {
  describe('the ledger', () => {
    it('lists each document as a link that opens it and keeps the library\'s own URL state', () => {
      mockUseDocuments.mockReturnValue(documentsResult(page([makeDoc(42, 'Electricity bill')])));
      renderScreen('/library?tag=12');
      expect(screen.getByRole('link', { name: /electricity bill/i })).toHaveAttribute(
        'href',
        '/library/document/42?tag=12',
      );
    });

    it('groups a newest-first list under its months', () => {
      mockUseDocuments.mockReturnValue(
        documentsResult(page([makeDoc(1, 'One', { created: '2026-12-04' }), makeDoc(2, 'Two', { created: '2026-11-27' })])),
      );
      renderScreen();
      expect(screen.getByRole('heading', { level: 2, name: 'December 2026' })).toBeInTheDocument();
      expect(screen.getByRole('heading', { level: 2, name: 'November 2026' })).toBeInTheDocument();
    });

    it('groups by sender when sorted by sender, and names what a document lacks', () => {
      mockUseDocuments.mockReturnValue(
        documentsResult(page([makeDoc(1, 'One'), makeDoc(2, 'Two', { correspondent: null, title: null })])),
      );
      renderScreen('/library?sort=sender');
      expect(screen.getByRole('heading', { level: 2, name: 'Brightwave Energy' })).toBeInTheDocument();
      expect(screen.getByRole('heading', { level: 2, name: 'Unknown sender' })).toBeInTheDocument();
      expect(screen.getByText('Untitled document')).toBeInTheDocument();
    });

    it('counts the documents in the header, and says how many match when filtered', () => {
      mockUseDocuments.mockReturnValue(documentsResult(page([makeDoc(1, 'One')], 14238)));
      const first = renderScreen();
      expect(screen.getByText('14,238 documents')).toBeInTheDocument();
      first.unmount();
      renderScreen('/library?q=gas');
      expect(screen.getByText('14,238 matching documents')).toBeInTheDocument();
    });

    it('switches to the grid and back through the URL', async () => {
      mockUseDocuments.mockReturnValue(documentsResult(page([makeDoc(1, 'One')])));
      renderScreen();
      await userEvent.click(screen.getByRole('radio', { name: 'Grid' }));
      expect(url()).toBe('/library?view=grid');
      await userEvent.click(screen.getByRole('radio', { name: 'List' }));
      expect(url()).toBe('/library');
    });
  });

  describe('states', () => {
    it('says what is loading', () => {
      mockUseDocuments.mockReturnValue(documentsResult(undefined, { isLoading: true }));
      renderScreen();
      expect(screen.getByRole('status')).toHaveTextContent('Loading documents');
      expect(screen.queryByText(/\d documents$/)).not.toBeInTheDocument();
    });

    it('offers a retry when the request fails', async () => {
      const refetch = vi.fn();
      mockUseDocuments.mockReturnValue({ ...documentsResult(undefined, { isError: true }), error: new Error('boom'), refetch });
      renderScreen();
      expect(screen.getByRole('alert')).toHaveTextContent('Could not load documents.');
      await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
      expect(refetch).toHaveBeenCalledTimes(1);
    });

    it('keeps the loaded documents when a background refetch fails', () => {
      mockUseDocuments.mockReturnValue(documentsResult(page([makeDoc(1, 'Doc one')]), { isError: true }));
      renderScreen();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(screen.getByText('Doc one')).toBeInTheDocument();
    });

    it('tells a starting index apart from a failure', () => {
      mockUseDocuments.mockReturnValue({
        ...documentsResult(undefined, { isError: true }),
        error: new ApiError(503, 'not ready'),
        refetch: vi.fn(),
      });
      renderScreen();
      expect(screen.getByRole('alert')).toHaveTextContent('The index is still starting up.');
    });

    it('says plainly that the start date is after the end date, and clears the dates', async () => {
      mockUseDocuments.mockReturnValue({
        ...documentsResult(undefined, { isError: true }),
        error: new ApiError(422, undefined, 'date_from must not be after date_to'),
        refetch: vi.fn(),
      });
      renderScreen('/library?q=gas&from=2026-12-01&to=2026-01-01');
      const alert = screen.getByRole('alert');
      expect(alert).toHaveTextContent('The start date is after the end date.');
      expect(alert).not.toHaveTextContent('date_from');
      await userEvent.click(screen.getByRole('button', { name: 'Clear dates' }));
      expect(url()).toBe('/library?q=gas');
    });

    it('says the library is empty when nothing is filtered', () => {
      mockUseDocuments.mockReturnValue(documentsResult(page([])));
      renderScreen();
      expect(screen.getByText('The library is empty.')).toBeInTheDocument();
    });

    it('says nothing matches when filtered, and Clear filters takes them all off', async () => {
      mockUseDocuments.mockReturnValue(documentsResult(page([])));
      renderScreen('/library?q=gas&type=4&tag=5&sort=title');
      expect(screen.getByText('No documents match.')).toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
      expect(url()).toBe('/library?sort=title');
    });

    it('does not call the library empty while a tag filter is unresolved', () => {
      mockUseFacets.mockReturnValue({ data: undefined, isLoading: true, isError: false });
      mockUseDocuments.mockReturnValue(documentsResult(page([])));
      renderScreen('/library?tag=1');
      expect(screen.getByText('No documents match.')).toBeInTheDocument();
    });
  });

  describe('sort with direction', () => {
    async function pickSort(name: string) {
      await userEvent.click(screen.getByRole('button', { name: /^Sort:/ }));
      await userEvent.click(await screen.findByRole('menuitemradio', { name }));
    }

    beforeEach(() => mockUseDocuments.mockReturnValue(documentsResult(page([makeDoc(1, 'One')]))));

    it('starts on Newest', () => {
      renderScreen();
      expect(screen.getByRole('button', { name: 'Sort: Newest' })).toBeInTheDocument();
      expect(lastQuery()).toMatchObject({ sort: 'created', descending: true });
    });

    it('asks for titles A to Z by default and Z to A on request', async () => {
      renderScreen();
      await pickSort('Title A to Z');
      expect(lastQuery()).toMatchObject({ sort: 'title', descending: false });
      expect(url()).toBe('/library?sort=title');
      await pickSort('Title Z to A');
      expect(lastQuery()).toMatchObject({ sort: 'title', descending: true });
      expect(url()).toBe('/library?sort=title&desc=1');
    });

    it('sorts by sender and by type using the API\'s names', async () => {
      renderScreen();
      await pickSort('Sender A to Z');
      expect(lastQuery().sort).toBe('sender');
      await pickSort('Type Z to A');
      expect(lastQuery()).toMatchObject({ sort: 'type', descending: true });
    });

    it('goes back to the first page when the order changes', async () => {
      renderScreen('/library?page=2');
      await pickSort('Oldest');
      expect(lastQuery()).toMatchObject({ page: 1, descending: false });
    });
  });

  describe('filters with counts', () => {
    const types = [entry('document_type', 1, 'Bills', 4), entry('document_type', 2, 'Tax', 0), entry('document_type', 3, 'Medical', 3)];

    beforeEach(() => {
      mockUseFacets.mockReturnValue(facetsResult({ document_types: types }));
      mockUseDocuments.mockReturnValue(documentsResult(page([makeDoc(1, 'One')])));
    });

    it('shows each kind with its count and leaves out kinds that match nothing', async () => {
      renderScreen();
      await userEvent.click(screen.getByRole('button', { name: 'All kinds' }));
      const menu = await screen.findByRole('menu', { name: 'Kind' });
      expect(within(menu).getByRole('menuitemradio', { name: /^All kinds\s*22$/ })).toBeInTheDocument();
      expect(within(menu).getByRole('menuitemradio', { name: /^Bills\s*4$/ })).toBeInTheDocument();
      expect(within(menu).queryByRole('menuitemradio', { name: /Tax/ })).not.toBeInTheDocument();
    });

    it('still offers a kind with no matches when it is the one chosen', async () => {
      renderScreen('/library?type=2');
      await userEvent.click(screen.getByRole('button', { name: 'Tax' }));
      expect(await screen.findByRole('menuitemradio', { name: /^Tax\s*0$/ })).toBeInTheDocument();
    });

    it('filters by the chosen kind from the first page, and All kinds lifts it', async () => {
      renderScreen('/library?page=2');
      await userEvent.click(screen.getByRole('button', { name: 'All kinds' }));
      await userEvent.click(await screen.findByRole('menuitemradio', { name: /^Medical/ }));
      expect(lastQuery()).toMatchObject({ document_type_id: 3, page: 1 });
      expect(url()).toBe('/library?type=3');
      await userEvent.click(screen.getByRole('button', { name: 'Medical' }));
      await userEvent.click(await screen.findByRole('menuitemradio', { name: /^All kinds/ }));
      expect(url()).toBe('/library');
    });

    describe('on a phone', () => {
      beforeEach(() => {
        window.matchMedia = ((query: string) => ({
          matches: query.includes('700px'),
          media: query,
          addEventListener: () => undefined,
          removeEventListener: () => undefined,
        })) as unknown as typeof window.matchMedia;
      });
      afterEach(() => {
        // @ts-expect-error: jsdom has no matchMedia, and the screen reads its absence as a desktop
        delete window.matchMedia;
      });

      it('puts the kinds in a row of chips with counts instead of a menu', async () => {
        renderScreen();
        const group = screen.getByRole('group', { name: 'Show' });
        expect(within(group).getByRole('button', { name: /^Bills\s*4$/ })).toBeInTheDocument();
        expect(within(group).queryByRole('button', { name: /Tax/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'All kinds' })).not.toBeInTheDocument();
        await userEvent.click(within(group).getByRole('button', { name: /^Medical/ }));
        expect(url()).toBe('/library?type=3');
      });
    });
  });

  describe('search and the other filters', () => {
    beforeEach(() => mockUseDocuments.mockReturnValue(documentsResult(page([makeDoc(1, 'One')]))));

    it('searches on Enter from the first page', async () => {
      renderScreen('/library?page=2');
      await userEvent.type(screen.getByRole('searchbox', { name: 'Search the library' }), 'energy{Enter}');
      expect(lastQuery()).toMatchObject({ query: 'energy', page: 1 });
      expect(url()).toBe('/library?q=energy');
    });

    it('shows the URL\'s search in the field and as a chip that clears both', async () => {
      renderScreen('/library?q=energy&tag=5');
      expect(screen.getByRole('searchbox')).toHaveValue('energy');
      await userEvent.click(screen.getByRole('button', { name: 'Remove “energy”' }));
      expect(url()).toBe('/library?tag=5');
      expect(screen.getByRole('searchbox')).toHaveValue('');
    });

    it('lifts the search when the field is emptied', async () => {
      renderScreen('/library?q=energy');
      await userEvent.clear(screen.getByRole('searchbox'));
      expect(url()).toBe('/library');
    });

    it('leaves a blank search out of the URL and clears the field', async () => {
      renderScreen();
      await userEvent.type(screen.getByRole('searchbox'), '   {Enter}');
      expect(url()).toBe('/library');
      expect(screen.getByRole('searchbox')).toHaveValue('');
    });

    it('names the chosen sender and tags on chips, and Clear all takes every filter off', async () => {
      mockUseFacets.mockReturnValue(
        facetsResult({ correspondents: [entry('correspondent', 2, 'Lumen Fibre', 3)], tags: [entry('tag', 5, 'Home', 2)] }),
      );
      renderScreen('/library?corr=2&tag=5&from=2025-01-05&q=gas&sort=title');
      expect(screen.getByText('Lumen Fibre')).toBeInTheDocument();
      expect(screen.getByText('Home')).toBeInTheDocument();
      expect(screen.getByText('From 5 Jan 2025')).toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: 'Clear all' }));
      expect(url()).toBe('/library?sort=title');
    });
  });

  describe('the filters dialog', () => {
    beforeEach(() => {
      mockUseFacets.mockReturnValue(
        facetsResult({
          correspondents: [entry('correspondent', 2, 'Lumen Fibre', 3)],
          tags: [entry('tag', 5, 'Home', 2), entry('tag', 6, 'Old', 0)],
        }),
      );
      mockUseDocuments.mockReturnValue(documentsResult(page([makeDoc(1, 'One')])));
    });

    it('refuses a start date after the end date with a plain message', async () => {
      renderScreen();
      await userEvent.click(screen.getByRole('button', { name: 'Filters' }));
      const dialog = await screen.findByRole('dialog', { name: 'Filters' });
      await userEvent.type(within(dialog).getByLabelText('To'), '2026-01-01');
      await userEvent.type(within(dialog).getByLabelText('From'), '2026-12-01');
      expect(within(dialog).getByRole('alert')).toHaveTextContent('The start date is after the end date.');
      expect(within(dialog).getByRole('button', { name: 'Apply' })).toBeDisabled();
    });

    it('offers tags with their counts, leaves out one that matches nothing, and applies from page one', async () => {
      renderScreen('/library?page=3');
      await userEvent.click(screen.getByRole('button', { name: 'Filters' }));
      const dialog = await screen.findByRole('dialog', { name: 'Filters' });
      expect(within(dialog).queryByRole('button', { name: /^Old/ })).not.toBeInTheDocument();
      await userEvent.click(within(dialog).getByRole('button', { name: /^Home\s*2$/ }));
      await userEvent.type(within(dialog).getByLabelText('From'), '2026-01-01');
      await userEvent.click(within(dialog).getByRole('button', { name: 'Apply' }));
      expect(lastQuery()).toMatchObject({ tag_ids: [5], date_from: '2026-01-01', page: 1 });
      expect(url()).toBe('/library?tag=5&from=2026-01-01');
      expect(screen.getByRole('button', { name: 'Filters (2)' })).toBeInTheDocument();
    });

    it('drops an edit that was not applied', async () => {
      renderScreen();
      await userEvent.click(screen.getByRole('button', { name: 'Filters' }));
      let dialog = await screen.findByRole('dialog', { name: 'Filters' });
      await userEvent.click(within(dialog).getByRole('button', { name: /^Home/ }));
      await userEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
      await userEvent.click(screen.getByRole('button', { name: 'Filters' }));
      dialog = await screen.findByRole('dialog', { name: 'Filters' });
      expect(within(dialog).getByRole('button', { name: /^Home/ })).toHaveAttribute('aria-pressed', 'false');
    });
  });

  describe('paging', () => {
    it('pages forwards and back', async () => {
      mockUseDocuments.mockReturnValue(documentsResult(page([makeDoc(1, 'One')], 50)));
      renderScreen('/library?page=2');
      expect(screen.getByText('Page 2 of 3')).toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: 'Next' }));
      expect(url()).toBe('/library?page=3');
      await userEvent.click(screen.getByRole('button', { name: 'Previous' }));
      await userEvent.click(screen.getByRole('button', { name: 'Previous' }));
      expect(url()).toBe('/library');
      expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled();
    });

    it('shows no pager for a single page', () => {
      mockUseDocuments.mockReturnValue(documentsResult(page([makeDoc(1, 'One')], 5)));
      renderScreen();
      expect(screen.queryByRole('navigation', { name: 'Pages' })).not.toBeInTheDocument();
    });

    it('goes to the last page, replacing history, when the page is past the end', () => {
      mockUseDocuments.mockReturnValue(documentsResult(page([], 50)));
      renderScreen('/library?page=99');
      expect(url()).toBe('/library?page=3');
      expect(screen.getByTestId('nav-type').textContent).toBe('REPLACE');
    });

    it('does not redirect on the previous query\'s total while new data loads', () => {
      mockUseDocuments.mockReturnValue({ ...documentsResult(page([], 5)), isPlaceholderData: true });
      renderScreen('/library?page=3');
      expect(url()).toBe('/library?page=3');
    });

    it('goes to page 1 when a past-the-end page has no results at all', () => {
      mockUseDocuments.mockReturnValue(documentsResult(page([], 0)));
      renderScreen('/library?page=4');
      expect(url()).toBe('/library');
    });
  });

  describe('scroll position on return', () => {
    const scrollTo = vi.fn();
    beforeEach(() => {
      scrollTo.mockReset();
      window.scrollTo = scrollTo as unknown as typeof window.scrollTo;
      sessionStorage.clear();
    });
    afterEach(() => vi.restoreAllMocks());

    it('restores the scroll position saved when a card was opened, once the list has rendered', async () => {
      const loaded = documentsResult({
        documents: [makeDoc(42, 'Invoice April')],
        total: 1,
        page: 1,
        page_size: 24,
      });
      mockUseDocuments.mockReturnValue(loaded);
      Object.defineProperty(window, 'scrollY', { value: 1806, configurable: true });
      const first = renderScreen();
      await userEvent.click(screen.getByRole('link', { name: /invoice april/i }));
      first.unmount();
      scrollTo.mockReset();

      // Back: the list is not cached, so it loads again before it renders.
      mockUseDocuments.mockReturnValue(documentsResult(undefined, { isLoading: true }));
      const { rerender } = render(
        <MemoryRouter initialEntries={['/library']}>
          <Routes>
            <Route path="*" element={<LibraryScreen />} />
          </Routes>
        </MemoryRouter>,
      );
      expect(scrollTo).not.toHaveBeenCalled();

      mockUseDocuments.mockReturnValue(loaded);
      rerender(
        <MemoryRouter initialEntries={['/library']}>
          <Routes>
            <Route path="*" element={<LibraryScreen />} />
          </Routes>
        </MemoryRouter>,
      );
      expect(scrollTo).toHaveBeenCalledWith(expect.objectContaining({ top: 1806 }));
    });

    const loadedList = () =>
      documentsResult({ documents: [makeDoc(42, 'Invoice April')], total: 1, page: 1, page_size: 24 });

    it('does not restore a saved position on a fresh visit that is not Back or Forward', async () => {
      mockUseDocuments.mockReturnValue(loadedList());
      // Whatever key the new entry gets, the store answers with an old offset.
      vi.spyOn(Storage.prototype, 'getItem').mockReturnValue('1806');
      const removeItem = vi.spyOn(Storage.prototype, 'removeItem');
      function ToLibrary() {
        const navigate = useNavigate();
        return <button onClick={() => void navigate('/library')}>Library link</button>;
      }
      render(
        <MemoryRouter initialEntries={['/']}>
          <Routes>
            <Route path="/" element={<ToLibrary />} />
            <Route path="/library" element={<LibraryScreen />} />
          </Routes>
        </MemoryRouter>,
      );
      await userEvent.click(screen.getByRole('button', { name: 'Library link' }));
      expect(screen.getByRole('heading', { level: 1, name: 'Library' })).toBeInTheDocument();
      expect(scrollTo).not.toHaveBeenCalled();
      expect(removeItem).toHaveBeenCalledWith(expect.stringMatching(/^library-scroll:/));
    });

    it('keeps the saved position after restoring it, so a second Back restores it too', () => {
      mockUseDocuments.mockReturnValue(loadedList());
      sessionStorage.setItem('library-scroll:default', '1806');
      const first = renderScreen();
      expect(scrollTo).toHaveBeenCalledWith(expect.objectContaining({ top: 1806 }));
      first.unmount();
      scrollTo.mockReset();
      renderScreen();
      expect(scrollTo).toHaveBeenCalledWith(expect.objectContaining({ top: 1806 }));
    });

    // Mounts the screen as the first one of a page load that was reached the given way.
    async function mountOnPageLoad(type: string, loadedUrl = window.location.href) {
      vi.resetModules();
      vi.spyOn(performance, 'getEntriesByType').mockReturnValue([
        { type, name: loadedUrl } as PerformanceNavigationTiming,
      ]);
      const { render: freshRender } = await import('@testing-library/react');
      const { MemoryRouter: FreshRouter, Routes: FreshRoutes, Route: FreshRoute } = await import('react-router-dom');
      const { LibraryScreen: FreshScreen } = await import('./LibraryScreen');
      const hooks = await import('../../../api/hooks');
      (hooks.useDocuments as ReturnType<typeof vi.fn>).mockReturnValue(loadedList());
      (hooks.useFacets as ReturnType<typeof vi.fn>).mockReturnValue(facetsResult());
      freshRender(
        <FreshRouter initialEntries={['/library']}>
          <FreshRoutes>
            <FreshRoute path="*" element={<FreshScreen />} />
          </FreshRoutes>
        </FreshRouter>,
      );
    }

    it('drops a stale position on a fresh page load, so a later reload is left to the browser', async () => {
      sessionStorage.setItem('library-scroll:default', '1806');
      await mountOnPageLoad('navigate');
      expect(scrollTo).not.toHaveBeenCalled();
      expect(sessionStorage.getItem('library-scroll:default')).toBeNull();

      await mountOnPageLoad('reload');
      expect(scrollTo).not.toHaveBeenCalled();
    });

    it('leaves a reload to the browser and drops the saved position', async () => {
      sessionStorage.setItem('library-scroll:default', '1806');
      await mountOnPageLoad('reload');
      expect(scrollTo).not.toHaveBeenCalled();
      expect(sessionStorage.getItem('library-scroll:default')).toBeNull();
    });

    it('restores on the first screen of a Back or Forward page load', async () => {
      sessionStorage.setItem('library-scroll:default', '1806');
      await mountOnPageLoad('back_forward');
      expect(scrollTo).toHaveBeenCalledWith(expect.objectContaining({ top: 1806 }));
    });

    it('restores on Back after the page was reloaded on another screen', async () => {
      sessionStorage.setItem('library-scroll:default', '1806');
      await mountOnPageLoad('reload', `${window.location.origin}/library/document/5`);
      expect(scrollTo).toHaveBeenCalledWith(expect.objectContaining({ top: 1806 }));
    });

    it('does not scroll when nothing was saved for this history entry', () => {
      mockUseDocuments.mockReturnValue(
        documentsResult({ documents: [makeDoc(1, 'Doc one')], total: 1, page: 1, page_size: 24 }),
      );
      renderScreen();
      expect(scrollTo).not.toHaveBeenCalled();
    });
  });
});
