import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import React from 'react';
import type { LlmProvider } from '../../../api/types';
import { ProviderChoice } from './ProviderChoice';

function Controlled({ start = 'openai' as LlmProvider | '', onChange = vi.fn() }) {
  const [value, setValue] = React.useState<LlmProvider | ''>(start);
  return (
    <ProviderChoice
      label="Provider for every job"
      value={value}
      providers={['openai', 'anthropic', 'ollama']}
      details={{
        openai: { kind: 'Cloud', state: 'Key added' },
        anthropic: { kind: 'Cloud', state: 'No key yet' },
        ollama: { kind: 'On your machine', state: 'Address set' },
      }}
      onChange={(next) => {
        onChange(next);
        setValue(next);
      }}
    />
  );
}

describe('ProviderChoice', () => {
  it('names each choice by its provider and describes it by what it needs', () => {
    render(<Controlled />);
    const anthropic = screen.getByRole('radio', { name: 'Anthropic' });
    expect(anthropic).toHaveAccessibleDescription('Cloud · No key yet');
    expect(screen.getByRole('radio', { name: 'OpenAI' })).toBeChecked();
  });

  it('is one tab stop, and the arrow keys move the choice and the focus, wrapping at the ends', async () => {
    const onChange = vi.fn();
    render(<Controlled onChange={onChange} />);
    await userEvent.tab();
    expect(screen.getByRole('radio', { name: 'OpenAI' })).toHaveFocus();
    await userEvent.keyboard('{ArrowRight}');
    expect(screen.getByRole('radio', { name: 'Anthropic' })).toHaveFocus();
    expect(screen.getByRole('radio', { name: 'Anthropic' })).toBeChecked();
    await userEvent.keyboard('{ArrowLeft}{ArrowLeft}');
    expect(screen.getByRole('radio', { name: 'Ollama' })).toBeChecked();
    expect(onChange.mock.calls.map(([p]) => p)).toEqual(['anthropic', 'openai', 'ollama']);
    await userEvent.tab();
    expect(document.body).toHaveFocus();
  });

  it('with nothing chosen, the first choice takes the tab stop and nothing is checked', async () => {
    render(<Controlled start="" />);
    expect(screen.getAllByRole('radio').filter((radio) => radio.getAttribute('aria-checked') === 'true')).toHaveLength(0);
    await userEvent.tab();
    expect(screen.getByRole('radio', { name: 'OpenAI' })).toHaveFocus();
  });
});
