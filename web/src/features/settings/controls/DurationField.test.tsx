import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { DurationUnit } from '../fieldModel';
import { DurationField } from './DurationField';

function Harness({ start, units, onValue }: { start: number; units: DurationUnit[]; onValue: (n: number) => void }): React.ReactElement {
  const [value, setValue] = React.useState(start);
  const [rejected, setRejected] = React.useState<string | undefined>(undefined);
  return (
    <DurationField
      label="Stay signed in for"
      value={value}
      min={1}
      max={315_360_000}
      units={units}
      rejected={rejected}
      onReject={(text) => setRejected(text ?? undefined)}
      onChange={(n) => {
        setValue(n);
        onValue(n);
      }}
    />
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
    expect(box()).toHaveAccessibleDescription('Enter a number from 1 to 3,650 days.');
  });

  it('shows a value the offered units cannot hold whole in one that can, and offers it', () => {
    render(<Harness start={5400} units={['hours', 'days']} onValue={vi.fn()} />);
    expect(box()).toHaveValue(90);
    expect(unit()).toHaveValue('minutes');
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual(['minutes', 'hours', 'days']);
  });
});
