import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import type { SourceDocument } from '../../../api/types';
import { AnswerText } from './AnswerText';

const source = (id: number): SourceDocument => ({
  document_id: id,
  title: `Document ${id}`,
  correspondent: null,
  document_type: null,
  created: null,
  snippet: '',
  paperless_url: '',
  score: 1,
  relevance_tier: 'strong',
});
const sources = [source(7), source(9)];

describe('AnswerText', () => {
  it('shows a pipe table as a table, with citations that open their source', () => {
    const onCite = vi.fn();
    render(
      <AnswerText
        answer={'Paid each year:\n\n| Year | Total |\n|------|------:|\n| 2029 | **40 EUR** [doc 9] |'}
        sources={sources}
        onCite={onCite}
      />,
    );
    const table = screen.getByRole('table');
    expect(within(table).getAllByRole('columnheader').map((th) => th.textContent)).toEqual(['Year', 'Total']);
    const cell = within(table).getAllByRole('cell')[1];
    expect(cell?.querySelector('strong')?.textContent).toBe('40');
    fireEvent.click(within(cell as HTMLElement).getByRole('button', { name: /Source 2/ }));
    expect(onCite).toHaveBeenCalledWith(2);
    expect(table.textContent).not.toContain('|');
  });

  it('shows bulleted and numbered lines as lists, and a heading as a heading', () => {
    render(<AnswerText answer={'### What is due\n- First [doc 7]\n- Second\n\n1. Call\n2. Send'} sources={sources} />);
    expect(screen.getByRole('heading', { level: 3 }).textContent).toBe('What is due');
    const [bullets, numbers] = screen.getAllByRole('list');
    expect(bullets?.tagName).toBe('UL');
    expect(within(bullets as HTMLElement).getAllByRole('listitem')).toHaveLength(2);
    expect(within(bullets as HTMLElement).getByRole('button', { name: /Source 1/ })).toBeTruthy();
    expect(numbers?.tagName).toBe('OL');
  });

  it('breaks the line at a single newline', () => {
    const { container } = render(<AnswerText answer={'Paid on 3 May.\nDue again in June.'} sources={sources} />);
    expect(container.querySelectorAll('p')).toHaveLength(1);
    expect(container.querySelectorAll('p br')).toHaveLength(1);
  });

  it('shows markup in the answer as text, never as elements', () => {
    const { container } = render(<AnswerText answer={'<b>Hi</b> <img src=x onerror=alert(1)>\n| a |'} sources={sources} />);
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('b')).toBeNull();
    expect(container.textContent).toContain('<b>Hi</b>');
  });
});
