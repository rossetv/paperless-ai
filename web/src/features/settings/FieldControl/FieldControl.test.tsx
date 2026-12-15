import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { FieldControl } from './FieldControl';
import type { SettingsField, ConfigValue } from '../fieldModel';

const textField: SettingsField = {
  key: 'MY_TEXT',
  label: 'Text field',
  hint: 'A text field',
  control: { kind: 'text' },
};

const numberField: SettingsField = {
  key: 'MY_NUMBER',
  label: 'Number field',
  hint: 'A number field',
  control: { kind: 'number', min: 0, max: 100 },
};

const toggleField: SettingsField = {
  key: 'MY_TOGGLE',
  label: 'Toggle field',
  hint: 'A toggle field',
  control: { kind: 'toggle' },
};

const segmentedField: SettingsField = {
  key: 'MY_SEG',
  label: 'Segmented field',
  hint: 'A segmented field',
  control: {
    kind: 'segmented',
    options: [
      { value: 'a', label: 'Option A' },
      { value: 'b', label: 'Option B' },
    ],
  },
};

const secretField: SettingsField = {
  key: 'MY_SECRET',
  label: 'Secret field',
  hint: 'A secret field',
  control: { kind: 'secret' },
  secret: true,
};

const listField: SettingsField = {
  key: 'MY_LIST',
  label: 'List field',
  hint: 'A list field',
  control: { kind: 'list' },
};

function noop(_key: string, _value: ConfigValue | null) {}

const UNREJECTED = { rejected: {}, onReject: () => undefined };

describe('FieldControl', () => {
  it('renders a text input for kind=text', () => {
    render(
      <FieldControl
        field={textField}
        value="hello"
        onChange={noop} {...UNREJECTED}
        controlId="setting-MY_TEXT"
      />,
    );
    expect(screen.getByDisplayValue('hello')).toBeInTheDocument();
  });

  it('renders a spinbutton for kind=number', () => {
    render(
      <FieldControl
        field={numberField}
        value={42}
        onChange={noop} {...UNREJECTED}
        controlId="setting-MY_NUMBER"
      />,
    );
    expect(screen.getByRole('spinbutton', { name: 'Number field' })).toHaveValue(42);
  });

  it('renders a switch for kind=toggle', () => {
    render(
      <FieldControl
        field={toggleField}
        value={true}
        onChange={noop} {...UNREJECTED}
      />,
    );
    expect(screen.getByRole('switch', { name: 'Toggle field' })).toHaveAttribute('aria-checked', 'true');
  });

  it('renders a radiogroup for kind=segmented', () => {
    render(
      <FieldControl
        field={segmentedField}
        value="a"
        onChange={noop} {...UNREJECTED}
      />,
    );
    expect(screen.getByRole('radio', { name: 'Option A' })).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByRole('radio', { name: 'Option B' })).toHaveAttribute('aria-checked', 'false');
  });

  it('selects the segmented option whose value differs only in case', () => {
    render(<FieldControl field={segmentedField} value="B" onChange={noop} {...UNREJECTED} />);
    expect(screen.getByRole('radio', { name: 'Option B' })).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByRole('radio', { name: 'Option A' })).toHaveAttribute('aria-checked', 'false');
  });

  it('renders a masked input for kind=secret', () => {
    render(
      <FieldControl
        field={secretField}
        value="********"
        onChange={noop} {...UNREJECTED}
        controlId="setting-MY_SECRET"
      />,
    );
    expect(screen.getByLabelText('Secret field')).toHaveValue('********');
  });

  it('renders a list field for kind=list', () => {
    render(
      <FieldControl
        field={listField}
        value={['x', 'y']}
        onChange={noop} {...UNREJECTED}
        controlId="setting-MY_LIST"
      />,
    );
    expect(screen.getByText('x')).toBeInTheDocument();
    expect(screen.getByText('y')).toBeInTheDocument();
  });

  // onChange wiring

  it('fires onChange with the field key and new value for a text change', async () => {
    const onChange = vi.fn();
    render(
      <FieldControl
        field={textField}
        value="hello"
        onChange={onChange}
        {...UNREJECTED}
        controlId="setting-MY_TEXT"
      />,
    );
    await userEvent.type(screen.getByDisplayValue('hello'), '!');
    expect(onChange).toHaveBeenCalledWith('MY_TEXT', 'hello!');
  });

  it('lets the box stand empty while a new number is typed, so it does not fill with its minimum', async () => {
    const onChange = vi.fn();
    const field: SettingsField = { ...numberField, control: { kind: 'number', min: 1, max: 100 } };
    function Host(): React.ReactElement {
      const [value, setValue] = React.useState<ConfigValue>(5);
      return (
        <FieldControl
          field={field}
          value={value}
          onChange={(key, next) => {
            onChange(key, next);
            if (next !== null) setValue(next);
          }}
          {...UNREJECTED}
        />
      );
    }
    render(<Host />);
    const box = screen.getByRole('spinbutton', { name: 'Number field' });
    await userEvent.tripleClick(box);
    await userEvent.keyboard('{Backspace}');
    expect(box).toHaveDisplayValue('');
    await userEvent.keyboard('20');
    expect(box).toHaveValue(20);
    expect(onChange).toHaveBeenLastCalledWith('MY_NUMBER', 20);
  });

  it('judges a box left empty as out of range, and lets Discard bring the number back', async () => {
    function Host(): React.ReactElement {
      const [rejected, setRejected] = React.useState<Record<string, string>>({});
      return (
        <>
          <FieldControl
            field={numberField}
            value={42}
            onChange={noop}
            rejected={rejected}
            onReject={(key, text) => setRejected(text === null ? {} : { [key]: text })}
          />
          <button type="button" onClick={() => setRejected({})}>
            Discard
          </button>
          <span data-testid="rejected">{JSON.stringify(rejected)}</span>
        </>
      );
    }
    render(<Host />);
    const box = screen.getByRole('spinbutton', { name: 'Number field' });
    await userEvent.clear(box);
    expect(box).not.toHaveAttribute('aria-invalid');
    await userEvent.tab();
    expect(box).toHaveAttribute('aria-invalid', 'true');
    expect(box).toHaveAccessibleDescription(/0 to 100/);
    expect(screen.getByTestId('rejected')).toHaveTextContent('{"MY_NUMBER":""}');
    await userEvent.click(screen.getByRole('button', { name: 'Discard' }));
    expect(box).toHaveValue(42);
  });

  it('says the range and keeps an out-of-range number out of the settings, without changing what was typed', async () => {
    const onChange = vi.fn();
    function Host(): React.ReactElement {
      const [rejected, setRejected] = React.useState<Record<string, string>>({});
      return (
        <FieldControl
          field={numberField}
          value={42}
          onChange={onChange}
          rejected={rejected}
          onReject={(key, text) => setRejected(text === null ? {} : { [key]: text })}
          controlId="setting-MY_NUMBER"
        />
      );
    }
    render(<Host />);
    const box = screen.getByRole('spinbutton', { name: 'Number field' });
    await userEvent.clear(box);
    onChange.mockClear();
    await userEvent.type(box, '150');
    expect(box).toHaveValue(150);
    expect(box).toHaveAttribute('aria-invalid', 'true');
    expect(box).toHaveAccessibleDescription(/0 to 100/);
    expect(onChange).not.toHaveBeenCalledWith('MY_NUMBER', 150);
    expect(onChange).not.toHaveBeenCalledWith('MY_NUMBER', 100);
    expect(onChange).toHaveBeenLastCalledWith('MY_NUMBER', 42);
    await userEvent.clear(box);
    await userEvent.type(box, '15');
    expect(box).not.toHaveAttribute('aria-invalid');
    expect(onChange).toHaveBeenLastCalledWith('MY_NUMBER', 15);
  });
});
