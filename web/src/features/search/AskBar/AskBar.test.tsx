import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AskBar } from './AskBar';

function Bar({ waiting = null, onSubmit = () => undefined }: { waiting?: string | null; onSubmit?: (q: string) => void }): React.ReactElement {
  const [value, setValue] = React.useState('');
  return (
    <AskBar
      value={value}
      onChange={setValue}
      onSubmit={onSubmit}
      placeholder="Ask a question"
      scopeLabel={null}
      onClearScope={() => undefined}
      anchor={null}
      docked={false}
      waiting={waiting}
    />
  );
}

const send = () => screen.getByRole('button', { name: 'Ask' });
const field = () => screen.getByRole('textbox', { name: 'Ask a question' });

describe('AskBar', () => {
  it('keeps the send button asleep until a word is typed, and puts it back to sleep when the field is cleared', async () => {
    const onSubmit = vi.fn();
    render(<Bar onSubmit={onSubmit} />);
    expect(send()).toBeDisabled();

    await userEvent.type(field(), '   ');
    expect(send()).toBeDisabled();

    await userEvent.type(field(), 'boiler');
    expect(send()).toBeEnabled();
    await userEvent.click(send());
    expect(onSubmit).toHaveBeenCalledWith('boiler');

    await userEvent.clear(field());
    expect(send()).toBeDisabled();
  });

  it('keeps the send button asleep while a question cannot be sent yet, even with text', async () => {
    render(<Bar waiting="You can ask once this answer is in." />);
    await userEvent.type(field(), 'boiler');
    expect(send()).toBeDisabled();
  });
});
