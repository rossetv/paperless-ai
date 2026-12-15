import React from 'react';
import { describe, it, expect } from 'vitest';
import { renderHook, render, fireEvent } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { useLibraryUrlState } from './useLibraryUrlState';

function makeWrapper(initialEntry: string) {
  return function Wrapper({ children }: { children: React.ReactNode }) {
    return <MemoryRouter initialEntries={[initialEntry]}>{children}</MemoryRouter>;
  };
}

function read(url: string) {
  return renderHook(() => useLibraryUrlState(), { wrapper: makeWrapper(url) }).result.current;
}

describe('useLibraryUrlState', () => {
  it('starts on newest first as a list, with no filters', () => {
    const { query, view } = read('/library');
    expect(query).toEqual({
      page: 1,
      page_size: 24,
      sort: 'created',
      descending: true,
      query: null,
      correspondent_id: null,
      document_type_id: null,
      tag_ids: [],
      date_from: null,
      date_to: null,
    });
    expect(view).toBe('list');
  });

  it('parses each parameter into the typed query', () => {
    const { query, view } = read(
      '/library?q=invoice&type=4&corr=2&tag=12&tag=33&from=2024-01-01&to=2024-12-31&sort=sender&desc=1&page=3&view=grid',
    );
    expect(query).toMatchObject({
      query: 'invoice',
      document_type_id: 4,
      correspondent_id: 2,
      tag_ids: [12, 33],
      date_from: '2024-01-01',
      date_to: '2024-12-31',
      sort: 'sender',
      descending: true,
      page: 3,
    });
    expect(view).toBe('grid');
  });

  it('reads titles, senders and types from A unless the URL says otherwise', () => {
    expect(read('/library?sort=title').query.descending).toBe(false);
    expect(read('/library?sort=sender').query.descending).toBe(false);
    expect(read('/library?sort=type').query.descending).toBe(false);
    expect(read('/library?sort=title&desc=1').query.descending).toBe(true);
    expect(read('/library?desc=0').query).toMatchObject({ sort: 'created', descending: false });
  });

  it('falls back to the default order for a sort it does not know', () => {
    expect(read('/library?sort=added').query).toMatchObject({ sort: 'created', descending: true });
    expect(read('/library?sort=nonsense').query.sort).toBe('created');
  });

  it('ignores non-integer ids and pages', () => {
    const { query } = read('/library?tag=12&tag=abc&tag=33&corr=-4&page=0');
    expect(query).toMatchObject({ tag_ids: [12, 33], correspondent_id: null, page: 1 });
  });

  function Probe({ next }: { next: Parameters<ReturnType<typeof useLibraryUrlState>['setQuery']>[0] | null }) {
    const state = useLibraryUrlState();
    const loc = useLocation();
    return (
      <>
        <button onClick={() => state.setQuery({ ...state.query, ...next })}>apply</button>
        <button onClick={() => state.setView('grid')}>grid</button>
        <button onClick={() => state.setView('list')}>list</button>
        <span data-testid="url">
          {loc.pathname}
          {loc.search}
        </span>
      </>
    );
  }

  function applied(next: object, from = '/library'): string {
    const { getByText, getByTestId, unmount } = render(
      <MemoryRouter initialEntries={[from]}>
        <Probe next={next as never} />
      </MemoryRouter>,
    );
    fireEvent.click(getByText('apply'));
    const result = getByTestId('url').textContent ?? '';
    unmount();
    return result;
  }

  it('writes a clean URL with the defaults left out', () => {
    expect(applied({ query: 'invoice', tag_ids: [5], page: 1, sort: 'created', descending: true })).toBe(
      '/library?q=invoice&tag=5',
    );
  });

  it('writes a direction only when it differs from the key\'s default', () => {
    expect(applied({ sort: 'title', descending: false })).toBe('/library?sort=title');
    expect(applied({ sort: 'title', descending: true })).toBe('/library?sort=title&desc=1');
    expect(applied({ sort: 'created', descending: false })).toBe('/library?desc=0');
  });

  it('writes view=grid and drops it when set back to the list', () => {
    const { getByText, getByTestId } = render(
      <MemoryRouter initialEntries={['/library']}>
        <Probe next={null} />
      </MemoryRouter>,
    );
    fireEvent.click(getByText('grid'));
    expect(getByTestId('url').textContent).toBe('/library?view=grid');
    fireEvent.click(getByText('list'));
    expect(getByTestId('url').textContent).toBe('/library');
  });
});
