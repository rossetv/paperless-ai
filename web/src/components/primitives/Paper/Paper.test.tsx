import { render, screen } from '@testing-library/react';
import { Paper, PaperThumb } from './Paper';

describe('Paper', () => {
  it('holds the document as an article by default', () => {
    render(<Paper>Electricity bill</Paper>);
    expect(screen.getByRole('article')).toHaveTextContent('Electricity bill');
  });
});

describe('PaperThumb', () => {
  it('shows the page image when there is one, hidden from assistive technology', () => {
    const { container } = render(<PaperThumb src="/thumb.png" />);
    expect(container.querySelector('img')).toHaveAttribute('src', '/thumb.png');
    expect(container.firstElementChild).toHaveAttribute('aria-hidden', 'true');
  });

  it('draws a blank sheet without an image', () => {
    const { container } = render(<PaperThumb />);
    expect(container.querySelector('img')).not.toBeInTheDocument();
  });
});
