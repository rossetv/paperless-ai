import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import React from 'react';
import { ModelOrder } from './ModelOrder';
import { modelOptions } from './ModelPicker';
import { CATALOGUE } from './__fixtures__/catalogue';

const START = ['claude-sonnet-5-5', 'claude-opus-5-5', 'claude-3-old'];

function Controlled({ onChange, start = START, listed = true }: { onChange: (next: string[]) => void; start?: string[]; listed?: boolean }) {
  const [models, setModels] = React.useState<string[]>(start);
  return (
    <ModelOrder
      label="Reading scans"
      idBase="setting-OCR_MODELS"
      models={models}
      options={listed ? modelOptions(CATALOGUE, 'anthropic', 'claude-sonnet-5-5') : []}
      placeholder="claude-…"
      catalogue={CATALOGUE}
      onChange={(next) => {
        onChange(next);
        setModels(next);
      }}
    />
  );
}

function setup(start = START, listed = true) {
  const onChange = vi.fn<(next: string[]) => void>();
  render(<Controlled onChange={onChange} start={start} listed={listed} />);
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

  it('with no models listed, a new backup typed letter by letter becomes a row and keeps the focus', async () => {
    const { last } = setup(START, false);
    await userEvent.click(screen.getByRole('button', { name: 'Add a backup' }));
    await userEvent.type(screen.getByRole('textbox', { name: 'Reading scans new backup' }), 'my-model');
    expect(last()).toEqual([...START, 'my-model']);
    const box = screen.getByRole('textbox', { name: 'Reading scans backup 3' });
    expect(box).toHaveFocus();
    expect(box).toHaveValue('my-model');
  });

  it('types a new backup’s id whole, even past a listed id on the way', async () => {
    const { last } = setup();
    await userEvent.click(screen.getByRole('button', { name: 'Add a backup' }));
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Reading scans new backup' }), '__other__');
    await userEvent.type(screen.getByRole('textbox', { name: 'Reading scans new backup, model ID' }), 'claude-3-old-2');
    expect(last()).toEqual([...START, 'claude-3-old-2']);
    expect(screen.getByRole('textbox', { name: 'Reading scans backup 3, model ID' })).toHaveFocus();
  });

  it('keeps the typed box while an own id is retyped until it matches a listed one', async () => {
    const { last } = setup(['claude-sonnet-5-5', 'my-own']);
    const box = screen.getByRole('textbox', { name: 'Reading scans backup 1, model ID' });
    await userEvent.clear(box);
    await userEvent.type(box, 'claude-opus-5-5');
    expect(last()).toEqual(['claude-sonnet-5-5', 'claude-opus-5-5']);
    expect(screen.getByRole('textbox', { name: 'Reading scans backup 1, model ID' })).toHaveFocus();
  });

  it('keeps a cleared id as an empty model, and asks for one', async () => {
    const { last } = setup(['claude-sonnet-5-5', 'my-own']);
    await userEvent.clear(screen.getByRole('textbox', { name: 'Reading scans backup 1, model ID' }));
    expect(last()).toEqual(['claude-sonnet-5-5', '']);
    expect(screen.getByText('Enter a model id, or remove this backup.')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Reading scans backup 1, model ID' })).toHaveFocus();
  });

  it('after a removal with a new backup’s picker open, the focus goes to that picker', async () => {
    setup();
    await userEvent.click(screen.getByRole('button', { name: 'Remove Claude Opus 5.5' }));
    await userEvent.click(screen.getByRole('button', { name: 'Add a backup' }));
    screen.getByRole('button', { name: 'Remove Claude 3 Old' }).focus();
    await userEvent.keyboard('{Enter}');
    expect(screen.getByRole('combobox', { name: 'Reading scans new backup' })).toHaveFocus();
  });

  it('Cancel and Escape close the new backup’s picker and give the focus back to adding one', async () => {
    setup();
    await userEvent.click(screen.getByRole('button', { name: 'Add a backup' }));
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByRole('button', { name: 'Add a backup' })).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    screen.getByRole('combobox', { name: 'Reading scans new backup' }).focus();
    await userEvent.keyboard('{Escape}');
    expect(screen.queryByRole('combobox', { name: 'Reading scans new backup' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Add a backup' })).toHaveFocus();
  });

  it('Escape while a word is still being composed leaves the new backup’s picker open', async () => {
    setup();
    await userEvent.click(screen.getByRole('button', { name: 'Add a backup' }));
    fireEvent.keyDown(screen.getByRole('combobox', { name: 'Reading scans new backup' }), { key: 'Escape', isComposing: true });
    expect(screen.getByRole('combobox', { name: 'Reading scans new backup' })).toBeInTheDocument();
  });

  it('a listed id pasted whole into the new backup’s box becomes a backup with the focus in it', async () => {
    const { last } = setup();
    await userEvent.click(screen.getByRole('button', { name: 'Add a backup' }));
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Reading scans new backup' }), '__other__');
    screen.getByRole('textbox', { name: 'Reading scans new backup, model ID' }).focus();
    await userEvent.paste('claude-opus-5-5');
    expect(last()).toEqual([...START, 'claude-opus-5-5']);
    expect(document.activeElement).toBe(screen.getByRole('combobox', { name: 'Reading scans backup 3' }));
  });

  it('names an empty row’s buttons and says when it is removed', async () => {
    setup(['claude-sonnet-5-5', '']);
    await userEvent.click(screen.getByRole('button', { name: 'Move empty backup 1 up' }));
    expect(screen.getByRole('status')).toHaveTextContent('Empty backup 1 is now the main model.');
    await userEvent.click(screen.getByRole('button', { name: 'Remove empty main model' }));
    expect(screen.getByRole('status')).toHaveTextContent('Empty main model removed.');
  });

  it('adds a backup at the end', async () => {
    const { last } = setup();
    await userEvent.click(screen.getByRole('button', { name: 'Add a backup' }));
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Reading scans new backup' }), 'claude-opus-5-5');
    expect(last()).toEqual([...START, 'claude-opus-5-5']);
  });
});
