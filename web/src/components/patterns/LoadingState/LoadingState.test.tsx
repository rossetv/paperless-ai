import { render, screen } from '@testing-library/react';
import { LoadingState } from './LoadingState';

describe('LoadingState', () => {
  it('tells screen readers what is loading, once', () => {
    render(<LoadingState label="Loading documents" />);
    const status = screen.getByRole('status');
    // The shown copy is aria-hidden, so the hidden label is all a screen reader gets.
    const heard = Array.from(status.children).filter((child) => child.getAttribute('aria-hidden') !== 'true');
    expect(heard.map((child) => child.textContent)).toEqual(['Loading documents']);
    expect(screen.getAllByRole('status')).toHaveLength(1);
  });
});
