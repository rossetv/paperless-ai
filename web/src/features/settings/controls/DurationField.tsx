import React from 'react';
import { cn } from '../../../lib/cn';
import { Icon } from '../../../components/primitives/Icon/Icon';
import field from '../../../components/primitives/Input/field.module.css';
import type { DurationUnit } from '../fieldModel';
import { NumberField } from './NumberField';
import { isWhole, naturalUnit, UNIT_SECONDS, unitName, unitRange } from './duration';
import styles from './controls.module.css';

export interface DurationFieldProps {
  id?: string | undefined;
  /** The accessible name of the number box; the unit picker is named after it. */
  label: string;
  /** In seconds. */
  value: number;
  onChange: (seconds: number) => void;
  rejected: string | undefined;
  onReject: (text: string | null) => void;
  /** In seconds. */
  min: number;
  max: number;
  units: readonly DurationUnit[];
}

/**
 * A length of time as a number and a unit ("7 days"), saved as seconds. A value that is not a
 * whole number of the chosen unit is shown in one it is, and that unit is offered too. Picking
 * another unit keeps the number and changes what it means: 7 days becomes 7 hours. A number the
 * new unit cannot take is kept in the box and refused, as if typed, and the value is not changed.
 * A value or refusal set from elsewhere (Discard, a reload) opens in the value's own unit again.
 */
export function DurationField({
  id,
  label,
  value,
  onChange,
  rejected,
  onReject,
  min,
  max,
  units,
}: DurationFieldProps): React.ReactElement {
  const [chosen, setChosen] = React.useState<DurationUnit>(() => naturalUnit(value, units));
  const [seen, setSeen] = React.useState({ value, rejected });
  // What this field last sent its owner, to tell its own edits from one made elsewhere.
  const sent = React.useRef({ value, rejected });
  if (seen.value !== value || seen.rejected !== rejected) {
    setSeen({ value, rejected });
    if (sent.current.value !== value || sent.current.rejected !== rejected) {
      sent.current = { value, rejected };
      setChosen(naturalUnit(value, units));
    }
  }

  const change = (seconds: number): void => {
    sent.current = { ...sent.current, value: seconds };
    onChange(seconds);
  };
  const reject = (text: string | null): void => {
    sent.current = { ...sent.current, rejected: text ?? undefined };
    onReject(text);
  };

  // A refused number stays in the unit it was refused in, even where the value is not whole there.
  const unit = rejected !== undefined || isWhole(value, chosen) ? chosen : naturalUnit(value, units);
  const size = UNIT_SECONDS[unit];
  const count = value / size;
  const range = unitRange(unit, min, max);

  const offered = (Object.keys(UNIT_SECONDS) as DurationUnit[]).filter((candidate) => {
    if (candidate === unit) return true;
    if (!units.includes(candidate)) return false;
    const fits = unitRange(candidate, min, max);
    return fits.min <= fits.max;
  });

  const pick = (next: DurationUnit): void => {
    setChosen(next);
    const typed = rejected !== undefined && rejected.trim() !== '' ? Number(rejected) : NaN;
    const number = Number.isFinite(typed) ? typed : count;
    const fits = unitRange(next, min, max);
    if (Number.isInteger(number) && number >= fits.min && number <= fits.max) {
      if (rejected !== undefined) reject(null);
      change(number * UNIT_SECONDS[next]);
    } else {
      reject(String(number));
    }
  };

  return (
    <span className={styles['duration']}>
      {/* Keyed by unit: a value to fall back to is only ever in the unit shown. */}
      <NumberField
        key={unit}
        id={id}
        label={label}
        value={count}
        min={range.min}
        max={range.max}
        rangeUnit={unit}
        whole
        onChange={(next) => change(next * size)}
        rejected={rejected}
        onReject={reject}
      />
      <span className={styles['duration-unit']}>
        <select
          aria-label={`${label}, unit`}
          value={unit}
          onChange={(event) => pick(event.target.value as DurationUnit)}
          className={cn(field['control'], field['compact'], styles['duration-select'])}
        >
          {offered.map((option) => (
            <option key={option} value={option}>
              {unitName(option, count)}
            </option>
          ))}
        </select>
        <Icon name="chevron-down" size="small" className={styles['select-chevron']} />
      </span>
    </span>
  );
}
