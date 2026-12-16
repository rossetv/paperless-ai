import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import React from 'react';
import { ModelOrder } from './ModelOrder';
import { modelOptions } from './ModelPicker';
import { CATALOGUE } from './__fixtures__/catalogue';

const START = ['claude-sonnet-5-5', 'claude-opus-5-5', 'claude-3-old'];

function Controlled({ onChange }: { onChange: (next: string[]) => void }) {
  const [models, setModels] = React.useState<string[]>(START);
  return (
    <ModelOrder
      label="Reading scans"
      idBase="setting-OCR_MODELS"
      models={models}
      options={modelOptions(CATALOGUE, 'anthropic', 'claude-sonnet-5-5')}
      placeholder="claude-…"
      catalogue={CATALOGUE}
      onChange={(next) => {
        onChange(next);
        setModels(next);
      }}
    />
  );
}

function setup() {
  const onChange = vi.fn<(next: string[]) => void>();
  render(<Controlled onChange={onChange} />);
  return { onChange, last: () => onChange.mock.calls.at(-1)?.[0] };
}

const picked = () => screen.getAllByRole('combobox').map((box) => (box as HTMLSelectElement).value);

describe('ModelOrder', () => {
  it('lists the main model first, then each backup in the order they are tried', () => {
    setup();
    expect(screen.getByRole('combobox', { name: 'Reading scans model' })).toHaveValue('claude-sonnet-5-5');
    expect(screen.getByRole('combobox', { name: 'Reading scans backup 1' })).toHaveValue('claude-opus-5-5');
    expect(screen.getByRole('combobox', { name: 'Reading scans backup 2' })).toHaveValue('claude-3-old');
  });

  it('moves a model down and up, saving the new order and saying where it went', async () => {
    const { last } = setup();
    await userEvent.click(screen.getByRole('button', { name: 'Move Claude Sonnet 5.5 down' }));
    expect(last()).toEqual(['claude-opus-5-5', 'claude-sonnet-5-5', 'claude-3-old']);
    expect(screen.getByRole('status')).toHaveTextContent('Claude Sonnet 5.5 is now backup 1 of 2.');
    expect(picked().slice(0, 2)).toEqual(['claude-opus-5-5', 'claude-sonnet-5-5']);
    await userEvent.click(screen.getByRole('button', { name: 'Move Claude 3 Old up' }));
    expect(last()).toEqual(['claude-opus-5-5', 'claude-3-old', 'claude-sonnet-5-5']);
  });

  it('moves a backup up to be the main model', async () => {
    const { last } = setup();
    await userEvent.click(screen.getByRole('button', { name: 'Move Claude Opus 5.5 up' }));
    expect(last()).toEqual(['claude-opus-5-5', 'claude-sonnet-5-5', 'claude-3-old']);
    expect(screen.getByRole('combobox', { name: 'Reading scans model' })).toHaveValue('claude-opus-5-5');
    expect(screen.getByRole('status')).toHaveTextContent('Claude Opus 5.5 is now the main model.');
  });

  it('keeps the focus on the button pressed, so a model can be moved again and again', async () => {
    const { last } = setup();
    await userEvent.click(screen.getByRole('button', { name: 'Move Claude 3 Old up' }));
    expect(screen.getByRole('button', { name: 'Move Claude 3 Old up' })).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    expect(last()).toEqual(['claude-3-old', 'claude-sonnet-5-5', 'claude-opus-5-5']);
    // At the top it cannot go further, and pressing again changes nothing.
    const up = screen.getByRole('button', { name: 'Move Claude 3 Old up' });
    expect(up).toHaveFocus();
    expect(up).toHaveAttribute('aria-disabled', 'true');
    await userEvent.keyboard('{Enter}');
    expect(last()).toEqual(['claude-3-old', 'claude-sonnet-5-5', 'claude-opus-5-5']);
  });

  it('removes a model, and the main model too while another is left to take its place', async () => {
    const { last } = setup();
    await userEvent.click(screen.getByRole('button', { name: 'Remove Claude Sonnet 5.5' }));
    expect(last()).toEqual(['claude-opus-5-5', 'claude-3-old']);
    await userEvent.click(screen.getByRole('button', { name: 'Remove Claude 3 Old' }));
    expect(screen.queryByRole('button', { name: /^Remove/ })).toBeNull();
    expect(within(screen.getByRole('list', { name: 'Reading scans models, in the order they are tried' })).getAllByRole('listitem')).toHaveLength(1);
  });

  it('after a removal by keyboard, the focus moves to the next Remove, else the one before, and the removal is said', async () => {
    setup();
    screen.getByRole('button', { name: 'Remove Claude Sonnet 5.5' }).focus();
    await userEvent.keyboard('{Enter}');
    expect(screen.getByRole('button', { name: 'Remove Claude Opus 5.5' })).toHaveFocus();
    expect(screen.getByRole('status')).toHaveTextContent('Claude Sonnet 5.5 removed.');
    screen.getByRole('button', { name: 'Remove Claude 3 Old' }).focus();
    await userEvent.keyboard('{Enter}');
    // One model left: nothing more to remove, so the focus goes on to adding one.
    expect(screen.getByRole('button', { name: 'Add a backup' })).toHaveFocus();
    expect(screen.getByRole('status')).toHaveTextContent('Claude 3 Old removed.');
  });

  it('after removing the last row, the focus moves to the Remove before it', async () => {
    setup();
    screen.getByRole('button', { name: 'Remove Claude 3 Old' }).focus();
    await userEvent.keyboard('{Enter}');
    expect(screen.getByRole('button', { name: 'Remove Claude Opus 5.5' })).toHaveFocus();
  });

  it('types a new backup’s id letter by letter, adding it only once it is done', async () => {
    const { onChange, last } = setup();
    await userEvent.click(screen.getByRole('button', { name: 'Add a backup' }));
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Reading scans new backup' }), '__other__');
    const box = screen.getByRole('textbox', { name: 'Reading scans new backup, model ID' });
    await userEvent.type(box, 'claude-own');
    expect(onChange).not.toHaveBeenCalled();
    expect(box).toHaveFocus();
    expect(box).toHaveValue('claude-own');
    await userEvent.keyboard('{Enter}');
    expect(last()).toEqual([...START, 'claude-own']);
  });

  it('keeps a model while its typed id is cleared and retyped, and saves it when the box is left', async () => {
    const { onChange, last } = setup();
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Reading scans backup 1' }), '__other__');
    const box = screen.getByRole('textbox', { name: 'Reading scans backup 1, model ID' });
    await userEvent.clear(box);
    await userEvent.type(box, 'claude-own');
    expect(onChange).not.toHaveBeenCalled();
    expect(box).toHaveFocus();
    await userEvent.tab();
    expect(last()).toEqual(['claude-sonnet-5-5', 'claude-own', 'claude-3-old']);
  });

  it('waits for Enter even when the id typed so far is a listed model', async () => {
    const { onChange, last } = setup();
    await userEvent.click(screen.getByRole('button', { name: 'Add a backup' }));
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Reading scans new backup' }), '__other__');
    await userEvent.type(screen.getByRole('textbox', { name: 'Reading scans new backup, model ID' }), 'claude-3-old-2{Enter}');
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(last()).toEqual([...START, 'claude-3-old-2']);
  });

  it('after a removal with a new backup’s picker open, the focus goes to that picker', async () => {
    setup();
    await userEvent.click(screen.getByRole('button', { name: 'Remove Claude Opus 5.5' }));
    await userEvent.click(screen.getByRole('button', { name: 'Add a backup' }));
    screen.getByRole('button', { name: 'Remove Claude 3 Old' }).focus();
    await userEvent.keyboard('{Enter}');
    expect(screen.getByRole('combobox', { name: 'Reading scans new backup' })).toHaveFocus();
  });

  it('adds a backup at the end', async () => {
    const { last } = setup();
    await userEvent.click(screen.getByRole('button', { name: 'Add a backup' }));
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Reading scans new backup' }), 'claude-opus-5-5');
    expect(last()).toEqual([...START, 'claude-opus-5-5']);
  });
});
