import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ErrorState } from './ErrorState';

describe('ErrorState', () => {
  it('announces what failed and why', () => {
    render(<ErrorState message="Could not load the library." detail="Paperless did not answer." />);
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('Could not load the library.');
    expect(alert).toHaveTextContent('Paperless did not answer.');
  });

  it('retries when the button is pressed', async () => {
    const onRetry = vi.fn();
    render(<ErrorState message="Could not load the library." onRetry={onRetry} />);
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('cannot be retried twice while a retry runs', async () => {
    const onRetry = vi.fn();
    render(<ErrorState message="Could not load the library." onRetry={onRetry} retrying />);
    const button = screen.getByRole('button', { name: /trying again/i });
    expect(button).toBeDisabled();
    await userEvent.click(button);
    expect(onRetry).not.toHaveBeenCalled();
  });

  it('offers no retry when there is nothing to retry', () => {
    render(<ErrorState message="This document no longer exists." />);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('can be the page heading', () => {
    render(<ErrorState message="Could not load the library." messageAs="h1" />);
    expect(screen.getByRole('heading', { level: 1, name: 'Could not load the library.' })).toBeInTheDocument();
  });
});
