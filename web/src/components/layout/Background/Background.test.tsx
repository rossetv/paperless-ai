import { render, screen } from '@testing-library/react';
import { Background } from './Background';

describe('Background', () => {
  it('sets how strongly the light shows, and hides itself from assistive technology', () => {
    render(<Background glow={0.36} />);
    const background = screen.getByTestId('background');
    expect(background).toHaveAttribute('aria-hidden', 'true');
    expect((background.firstElementChild as HTMLElement).style.getPropertyValue('--glow')).toBe('0.36');
  });
});
