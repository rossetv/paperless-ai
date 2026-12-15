import { render, screen } from '@testing-library/react';
import { Card } from './Card';

describe('Card', () => {
  it('renders its content in the element asked for', () => {
    render(<Card as="section">Content</Card>);
    expect(screen.getByText('Content').tagName).toBe('SECTION');
  });

  it('is a div by default', () => {
    render(<Card>Content</Card>);
    expect(screen.getByText('Content').tagName).toBe('DIV');
  });
});
