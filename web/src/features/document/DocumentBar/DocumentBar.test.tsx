import React from 'react';
import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter, useLocation, useNavigationType } from 'react-router-dom';
import { DocumentBar } from './DocumentBar';

function Where(): React.ReactElement {
  const { pathname, search } = useLocation();
  return <p data-testid="where">{`${useNavigationType()} ${pathname}${search}`}</p>;
}

function renderBar(entries: Array<string | { pathname: string; search?: string; state?: unknown }>) {
  render(
    <MemoryRouter initialEntries={entries} initialIndex={entries.length - 1}>
      <Where />
      <DocumentBar parent={{ screen: 'search', search: '?q=rent' }} />
    </MemoryRouter>,
  );
}

const OPENED_FROM_ANSWER = { openedFromAnswer: true };

describe('DocumentBar back link to the answer', () => {
  it('steps back in history when the answer is the previous entry, so its place is restored', () => {
    renderBar(['/?q=rent', { pathname: '/document/5', search: '?q=rent', state: OPENED_FROM_ANSWER }]);
    fireEvent.click(screen.getByRole('link', { name: 'Back to the answer' }));
    expect(screen.getByTestId('where')).toHaveTextContent('POP /?q=rent');
  });

  it('links to the answer when the document was opened cold', () => {
    renderBar(['/document/5?q=rent']);
    fireEvent.click(screen.getByRole('link', { name: 'Back to the answer' }));
    expect(screen.getByTestId('where')).toHaveTextContent('PUSH /?q=rent');
  });

  it('links to the answer when the document was reached by a redirect and not opened from the answer', () => {
    renderBar(['/login', '/document/5?q=rent']);
    fireEvent.click(screen.getByRole('link', { name: 'Back to the answer' }));
    expect(screen.getByTestId('where')).toHaveTextContent('PUSH /?q=rent');
  });
});
