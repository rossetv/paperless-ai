import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { CreateKeySheet } from './CreateKeySheet';

vi.mock('../../../api/hooks', () => ({
  useCreateApiKey: () => ({
    isPending: false,
    mutateAsync: () => Promise.resolve({ secret: 'pk_secret', api_key: { daily_token_quota: 0 } }),
  }),
}));

describe('CreateKeySheet', () => {
  it('asks before closing an uncopied key, and a second Escape keeps the sheet open', async () => {
    const onClose = vi.fn();
    render(<CreateKeySheet isOpen onClose={onClose} />);
    await userEvent.type(screen.getByRole('textbox'), 'Backup');
    await userEvent.click(screen.getByRole('button', { name: 'Create key' }));
    await screen.findByTestId('key-secret');

    await userEvent.keyboard('{Escape}');
    expect(screen.getByRole('alertdialog', { name: 'Close without copying' })).toBeInTheDocument();

    await userEvent.keyboard('{Escape}');
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(screen.getByTestId('key-secret')).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });
});
