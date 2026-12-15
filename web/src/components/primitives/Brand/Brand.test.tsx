import { render, screen } from '@testing-library/react';
import { Brand } from './Brand';

describe('Brand', () => {
  it('reads as the product name', () => {
    const { container } = render(<Brand />);
    expect(container.textContent).toBe('Paperless AI');
  });

  it('sets its size in px', () => {
    render(<Brand size={20} data-testid="brand" />);
    expect(screen.getByTestId('brand').style.fontSize).toBe('20px');
  });
});
