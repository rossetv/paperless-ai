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

describe('FieldControl', () => {
  it('renders a text input for kind=text', () => {
    render(
      <FieldControl
        field={textField}
        value="hello"
        onChange={noop}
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
        onChange={noop}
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
        onChange={noop}
      />,
    );
    expect(screen.getByRole('switch', { name: 'Toggle field' })).toHaveAttribute('aria-checked', 'true');
  });

  it('renders a radiogroup for kind=segmented', () => {
    render(
      <FieldControl
        field={segmentedField}
        value="a"
        onChange={noop}
      />,
    );
    expect(screen.getByRole('radio', { name: 'Option A' })).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByRole('radio', { name: 'Option B' })).toHaveAttribute('aria-checked', 'false');
  });

  it('selects the segmented option whose value differs only in case', () => {
    render(<FieldControl field={segmentedField} value="B" onChange={noop} />);
    expect(screen.getByRole('radio', { name: 'Option B' })).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByRole('radio', { name: 'Option A' })).toHaveAttribute('aria-checked', 'false');
  });

  it('renders a masked input for kind=secret', () => {
    render(
      <FieldControl
        field={secretField}
        value="********"
        onChange={noop}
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
        onChange={noop}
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
        controlId="setting-MY_TEXT"
      />,
    );
    await userEvent.type(screen.getByDisplayValue('hello'), '!');
    expect(onChange).toHaveBeenCalledWith('MY_TEXT', 'hello!');
  });
});
