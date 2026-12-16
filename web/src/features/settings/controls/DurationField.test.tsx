import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { DurationUnit } from '../fieldModel';
import { DurationField } from './DurationField';

function Harness({
  start,
  units,
  onValue,
  max = 86_400 * 3650,
}: {
  start: number;
  units: DurationUnit[];
  onValue: (n: number) => void;
  max?: number;
}): React.ReactElement {
  const [value, setValue] = React.useState(start);
  const [rejected, setRejected] = React.useState<string | undefined>(undefined);
  return (
    <>
      <button
        type="button"
        onClick={() => {
          setValue(start);
          setRejected(undefined);
        }}
      >
        Discard
      </button>
      <DurationField
      label="Stay signed in for"
      value={value}
      min={1}
      max={max}
      units={units}
      rejected={rejected}
      onReject={(text) => setRejected(text ?? undefined)}
      onChange={(n) => {
        setValue(n);
        onValue(n);
      }}
      />
    </>
  );
}

const box = () => screen.getByRole('spinbutton', { name: 'Stay signed in for' });
const unit = () => screen.getByRole('combobox', { name: 'Stay signed in for, unit' });

describe('DurationField', () => {
  it('shows seconds in their natural unit and saves what is typed back as seconds', async () => {
    const onValue = vi.fn();
    render(<Harness start={604_800} units={['hours', 'days']} onValue={onValue} />);
    expect(box()).toHaveValue(7);
    expect(unit()).toHaveValue('days');
    await userEvent.click(screen.getByRole('button', { name: 'Increase Stay signed in for' }));
    expect(onValue).toHaveBeenLastCalledWith(8 * 86_400);
  });

  it('keeps the number when another unit is picked', async () => {
    const onValue = vi.fn();
    render(<Harness start={604_800} units={['hours', 'days']} onValue={onValue} />);
    await userEvent.selectOptions(unit(), 'hours');
    expect(onValue).toHaveBeenLastCalledWith(7 * 3600);
    expect(box()).toHaveValue(7);
  });

  it('says the range in the unit shown when a number past it is typed', async () => {
    render(<Harness start={604_800} units={['hours', 'days']} onValue={vi.fn()} />);
    await userEvent.clear(box());
    await userEvent.type(box(), '5000');
    expect(box()).toHaveAccessibleDescription('Enter a whole number from 1 to 3,650 days.');
  });

  it('refuses a fraction of a unit, so only whole seconds are saved', async () => {
    const onValue = vi.fn();
    render(<Harness start={7200} units={['hours', 'days']} onValue={onValue} />);
    await userEvent.clear(box());
    await userEvent.type(box(), '1.0001');
    expect(onValue.mock.calls.every(([seconds]) => Number.isInteger(seconds))).toBe(true);
    expect(box()).toHaveAttribute('aria-invalid', 'true');
    expect(box()).toHaveAccessibleDescription('Enter a whole number from 1 to 87,600 hours.');
  });

  it('keeps the unit and the value from before a refused entry, emptied or past the range', async () => {
    const onValue = vi.fn();
    render(<Harness start={7200} units={['hours', 'days']} onValue={onValue} />);
    await userEvent.clear(box());
    await userEvent.type(box(), '2.5');
    expect(unit()).toHaveValue('hours');
    await userEvent.clear(box());
    await userEvent.tab();
    expect(onValue).toHaveBeenLastCalledWith(7200);
    expect(box()).toHaveValue(2);
    await userEvent.clear(box());
    await userEvent.type(box(), '99999');
    expect(onValue).toHaveBeenLastCalledWith(7200);
  });

  it('falls back to the value in the new unit after the unit is changed', async () => {
    const onValue = vi.fn();
    render(<Harness start={7200} units={['minutes', 'hours']} onValue={onValue} />);
    await userEvent.click(box());
    await userEvent.selectOptions(unit(), 'minutes');
    expect(onValue).toHaveBeenLastCalledWith(120);
    await userEvent.clear(box());
    await userEvent.tab();
    expect(onValue).toHaveBeenLastCalledWith(120);
    await userEvent.clear(box());
    await userEvent.type(box(), '9999999');
    expect(onValue).toHaveBeenLastCalledWith(120);
    expect(box()).toHaveAccessibleDescription('Enter a whole number from 1 to 5,256,000 minutes.');
  });

  it('opens in the saved value\'s own unit again after Discard', async () => {
    render(<Harness start={172_800} units={['hours', 'days']} onValue={vi.fn()} />);
    await userEvent.selectOptions(unit(), 'hours');
    expect(box()).toHaveValue(2);
    await userEvent.click(screen.getByRole('button', { name: 'Discard' }));
    expect(unit()).toHaveValue('days');
    expect(box()).toHaveValue(2);
  });

  it('keeps the number on a unit switch that takes it past the range, and says the range', async () => {
    const onValue = vi.fn();
    render(<Harness start={86_400} units={['minutes', 'hours', 'days']} max={604_800} onValue={onValue} />);
    await userEvent.selectOptions(unit(), 'minutes');
    expect(box()).toHaveValue(1);
    await userEvent.clear(box());
    await userEvent.type(box(), '1440');
    expect(onValue).toHaveBeenLastCalledWith(86_400);
    await userEvent.selectOptions(unit(), 'days');
    expect(unit()).toHaveValue('days');
    expect(box()).toHaveValue(1440);
    expect(box()).toHaveAttribute('aria-invalid', 'true');
    expect(box()).toHaveAccessibleDescription('Enter a whole number from 1 to 7 days.');
    expect(onValue).toHaveBeenLastCalledWith(86_400);
  });

  it('shows a value the offered units cannot hold whole in one that can, and offers it', () => {
    render(<Harness start={5400} units={['hours', 'days']} onValue={vi.fn()} />);
    expect(box()).toHaveValue(90);
    expect(unit()).toHaveValue('minutes');
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual(['minutes', 'hours', 'days']);
  });
});
