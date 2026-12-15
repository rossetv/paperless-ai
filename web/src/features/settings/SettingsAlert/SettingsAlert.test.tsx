import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { SettingsAlert } from './SettingsAlert';

describe('SettingsAlert', () => {
  it('says its message as an alert and goes when dismissed', async () => {
    const onDismiss = vi.fn();
    render(<SettingsAlert message="Could not reach Ollama." onDismiss={onDismiss} />);
    expect(screen.getByRole('alert')).toHaveTextContent('Could not reach Ollama.');
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(onDismiss).toHaveBeenCalledOnce();
  });
});
