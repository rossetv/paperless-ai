import { render, screen } from '@testing-library/react';
import { LoadingState } from './LoadingState';

describe('LoadingState', () => {
  it('tells screen readers what is loading, once', () => {
    render(<LoadingState label="Loading documents" />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading documents');
    expect(screen.getAllByRole('status')).toHaveLength(1);
  });
});
