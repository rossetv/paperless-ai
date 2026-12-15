import React from 'react';
import { describe, it, expect } from 'vitest';
import { render, fireEvent } from '@testing-library/react';
import { MemoryRouter, useLocation, useNavigationType } from 'react-router-dom';
import { useSearchUrlState } from './useSearchUrlState';

describe('useSearchUrlState', () => {
  it('parses q and the filter params from the URL', () => {
    function Probe() {
      const { query, filters } = useSearchUrlState();
      return (
        <div data-testid="state">
          {JSON.stringify({ query, filters })}
        </div>
      );
    }
    const { getByTestId } = render(
      <MemoryRouter initialEntries={['/?q=invoice&tag=5&tag=8&type=2&corr=3&from=2024-01-01&to=2024-12-31']}>
        <Probe />
      </MemoryRouter>,
    );
    const parsed = JSON.parse(getByTestId('state').textContent!);
    expect(parsed.query).toBe('invoice');
    expect(parsed.filters.tag_ids).toEqual([5, 8]);
    expect(parsed.filters.document_type_id).toBe(2);
    expect(parsed.filters.correspondent_id).toBe(3);
    expect(parsed.filters.date_from).toBe('2024-01-01');
    expect(parsed.filters.date_to).toBe('2024-12-31');
  });

  it('returns an empty query and empty filters on /', () => {
    function Probe() {
      const { query, filters } = useSearchUrlState();
      return <div data-testid="state">{JSON.stringify({ query, filters })}</div>;
    }
    const { getByTestId } = render(
      <MemoryRouter initialEntries={['/']}>
        <Probe />
      </MemoryRouter>,
    );
    const parsed = JSON.parse(getByTestId('state').textContent!);
    expect(parsed.query).toBe('');
    expect(parsed.filters).toEqual({
      tag_ids: [],
      correspondent_id: null,
      document_type_id: null,
      date_from: null,
      date_to: null,
    });
  });

  it('setQuery + setFilters write a clean URL', () => {
    function Probe() {
      const { setQuery, setFilters } = useSearchUrlState();
      const loc = useLocation();
      return (
        <>
          <button data-testid="q" onClick={() => setQuery('invoice')}>q</button>
          <button
            data-testid="f"
            onClick={() =>
              setFilters({
                tag_ids: [5],
                correspondent_id: null,
                document_type_id: null,
                date_from: null,
                date_to: null,
              })
            }
          >
            f
          </button>
          <span data-testid="url">{loc.pathname}{loc.search}</span>
        </>
      );
    }
    const { getByTestId } = render(
      <MemoryRouter initialEntries={['/']}>
        <Probe />
      </MemoryRouter>,
    );
    fireEvent.click(getByTestId('q'));
    expect(getByTestId('url').textContent).toBe('/?q=invoice');
    fireEvent.click(getByTestId('f'));
    // Setting filters preserves the existing q.
    expect(getByTestId('url').textContent).toBe('/?q=invoice&tag=5');
  });

  it('reads the documents a question is kept to, each valid id once', () => {
    function Probe() {
      const { documentIds } = useSearchUrlState();
      return <div data-testid="ids">{documentIds.join(',')}</div>;
    }
    const { getByTestId } = render(
      <MemoryRouter initialEntries={['/?q=x&doc=3&doc=abc&doc=3&doc=-1&doc=9']}>
        <Probe />
      </MemoryRouter>,
    );
    expect(getByTestId('ids').textContent).toBe('3,9');
  });

  it('writes the scope with the question and can replace the entry for a follow-up', () => {
    function Probe() {
      const { setQuery } = useSearchUrlState();
      const loc = useLocation();
      return (
        <>
          <button data-testid="scoped" onClick={() => setQuery('total due', { documentIds: [4, 5] })}>a</button>
          <button data-testid="follow" onClick={() => setQuery('and the date?', { replace: true })}>b</button>
          <span data-testid="url">{loc.search}</span>
          <span data-testid="nav">{useNavigationType()}</span>
        </>
      );
    }
    const { getByTestId } = render(
      <MemoryRouter initialEntries={['/?tag=2']}>
        <Probe />
      </MemoryRouter>,
    );
    fireEvent.click(getByTestId('scoped'));
    expect(getByTestId('url').textContent).toBe('?q=total+due&tag=2&doc=4&doc=5');
    expect(getByTestId('nav').textContent).toBe('PUSH');
    fireEvent.click(getByTestId('follow'));
    expect(getByTestId('url').textContent).toBe('?q=and+the+date%3F&tag=2&doc=4&doc=5');
    expect(getByTestId('nav').textContent).toBe('REPLACE');
  });
});
