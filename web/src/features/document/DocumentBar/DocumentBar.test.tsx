import React from 'react';
import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter, useLocation, useNavigationType } from 'react-router-dom';
import { DocumentBar } from './DocumentBar';

function Where(): React.ReactElement {
  const { pathname, search } = useLocation();
  return <p data-testid="where">{`${useNavigationType()} ${pathname}${search}`}</p>;
}

function renderBar(entries: string[]) {
  render(
    <MemoryRouter initialEntries={entries} initialIndex={entries.length - 1}>
      <Where />
      <DocumentBar parent={{ screen: 'search', search: '?q=rent' }} />
    </MemoryRouter>,
  );
}

describe('DocumentBar back link to the answer', () => {
  it('steps back in history when the answer is the previous entry, so its place is restored', () => {
    renderBar(['/?q=rent', '/document/5?q=rent']);
    fireEvent.click(screen.getByRole('link', { name: 'Back to the answer' }));
    expect(screen.getByTestId('where')).toHaveTextContent('POP /?q=rent');
  });

  it('links to the answer when the document was opened cold', () => {
    renderBar(['/document/5?q=rent']);
    fireEvent.click(screen.getByRole('link', { name: 'Back to the answer' }));
    expect(screen.getByTestId('where')).toHaveTextContent('PUSH /?q=rent');
  });
});
