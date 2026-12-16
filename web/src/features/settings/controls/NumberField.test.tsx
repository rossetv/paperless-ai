import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { NumberField } from './NumberField';

function Harness({ onValue }: { onValue: (n: number) => void }): React.ReactElement {
  const [value, setValue] = React.useState(5);
  const [rejected, setRejected] = React.useState<string | undefined>(undefined);
  return (
    <NumberField
      label="Limit"
      value={value}
      min={1}
      max={100}
      rejected={rejected}
      onReject={(text) => setRejected(text ?? undefined)}
      onChange={(n) => {
        setValue(n);
        onValue(n);
      }}
    />
  );
}

describe('NumberField', () => {
  it('puts the value from before the typing back when the box is emptied and left', async () => {
    const onValue = vi.fn();
    render(<Harness onValue={onValue} />);
    const box = screen.getByRole('spinbutton', { name: 'Limit' });
    await userEvent.clear(box);
    await userEvent.type(box, '20');
    await userEvent.clear(box);
    await userEvent.tab();
    expect(onValue).toHaveBeenLastCalledWith(5);
    await userEvent.click(screen.getByRole('button', { name: 'Increase Limit' }));
    expect(onValue).toHaveBeenLastCalledWith(6);
  });
});

describe('NumberField with a value stored out of its range', () => {
  it('says plainly that it is kept and what new values must be, without marking it wrong', () => {
    const onReject = vi.fn();
    render(<NumberField label="Limit" value={9999} min={1} max={100} rejected={undefined} onReject={onReject} onChange={vi.fn()} />);
    const box = screen.getByRole('spinbutton', { name: 'Limit' });
    expect(box).toHaveValue(9999);
    expect(box).not.toHaveAttribute('aria-invalid');
    expect(box).toHaveAccessibleDescription('9,999 is kept. New values must be 1 to 100.');
    expect(onReject).not.toHaveBeenCalled();
  });
});

describe('NumberField typing the stored out-of-range value back', () => {
  function StoredHarness(): React.ReactElement {
    const [value, setValue] = React.useState(9999);
    const [rejected, setRejected] = React.useState<string | undefined>(undefined);
    return (
      <NumberField
        label="Limit"
        value={value}
        min={1}
        max={100}
        rejected={rejected}
        onReject={(text) => setRejected(text ?? undefined)}
        onChange={setValue}
      />
    );
  }

  it('accepts it like leaving it untouched, and still refuses any other value out of range', async () => {
    render(<StoredHarness />);
    const box = screen.getByRole('spinbutton', { name: 'Limit' });
    await userEvent.clear(box);
    await userEvent.type(box, '9999');
    expect(box).toHaveValue(9999);
    expect(box).not.toHaveAttribute('aria-invalid');
    expect(box).toHaveAccessibleDescription('9,999 is kept. New values must be 1 to 100.');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await userEvent.clear(box);
    await userEvent.type(box, '5000');
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a number from 1 to 100.');
    expect(box).toHaveAttribute('aria-invalid', 'true');
    expect(box).toHaveValue(5000);
  });
});
