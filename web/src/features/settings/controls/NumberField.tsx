import React from 'react';
import styles from './controls.module.css';

export interface NumberFieldProps {
  value: number;
  onChange: (value: number) => void;
  /** The accessible name of the number box; the buttons are named after it. */
  label: string;
  min?: number;
  max?: number;
  /** What − and + move by; a fraction such as 0.01 keeps that many decimals. */
  step?: number;
  /** A unit after the number: "s", "px", "chars". */
  suffix?: string | undefined;
}

/**
 * A number box between − and +. Every change is held to [min, max]; an emptied box counts as
 * min, so the draft never holds something the server would refuse as a number.
 */
export function NumberField({
  value,
  onChange,
  label,
  min = 0,
  max = Number.MAX_SAFE_INTEGER,
  step = 1,
  suffix,
}: NumberFieldProps): React.ReactElement {
  const [draft, setDraft] = React.useState(String(value));
  const [shown, setShown] = React.useState(value);
  if (value !== shown) {
    setShown(value);
    setDraft(String(value));
  }

  const clamp = (n: number): number => Math.min(max, Math.max(min, n));
  const decimals = (String(step).split('.')[1] ?? '').length;
  // 0.6 + 0.01 is 0.6100000000000001 in floating point.
  const snap = (n: number): number => (decimals > 0 ? Number(n.toFixed(decimals)) : n);

  const handleType = (raw: string): void => {
    setDraft(raw);
    const parsed = raw === '' ? min : Number(raw);
    if (Number.isNaN(parsed)) return;
    const clamped = clamp(parsed);
    if (clamped !== parsed) setDraft(String(clamped));
    onChange(clamped);
  };

  return (
    <span className={styles['number']}>
      <button
        type="button"
        className={styles['step']}
        aria-label={`Decrease ${label}`}
        disabled={value <= min}
        onClick={() => onChange(clamp(snap(value - step)))}
      >
        <span aria-hidden="true">−</span>
      </button>
      <span className={styles['number-value']}>
        <input
          type="number"
          inputMode={decimals > 0 ? 'decimal' : 'numeric'}
          aria-label={label}
          value={draft}
          min={min}
          max={max}
          step={step}
          onChange={(event) => handleType(event.target.value)}
          className={styles['number-input']}
          style={{ width: `${Math.max(2, draft.length) + 1}ch` }}
        />
        {suffix !== undefined && <span className={styles['suffix']}>{suffix}</span>}
      </span>
      <button
        type="button"
        className={styles['step']}
        aria-label={`Increase ${label}`}
        disabled={value >= max}
        onClick={() => onChange(clamp(snap(value + step)))}
      >
        <span aria-hidden="true">+</span>
      </button>
    </span>
  );
}
