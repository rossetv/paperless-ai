import React from 'react';
import styles from './controls.module.css';

export interface NumberFieldProps {
  id?: string | undefined;
  value: number;
  onChange: (value: number) => void;
  /**
   * What the person typed outside [min, max], held by the owner so that it outlives the box (on
   * another page, in a folded section) and is cleared with the other edits.
   */
  rejected: string | undefined;
  /** Called with the text typed outside [min, max], or `null` once the box holds a number in range. */
  onReject: (text: string | null) => void;
  /** The accessible name of the number box; the buttons are named after it. */
  label: string;
  min?: number;
  max: number;
  /** What − and + move by; a fraction such as 0.01 keeps that many decimals. */
  step?: number;
  /** A unit after the number: "s", "px", "chars". */
  suffix?: string | undefined;
  /** The unit the range is in, when another control beside the box names it: "minutes". */
  rangeUnit?: string | undefined;
  /** Only whole numbers: a fraction is refused as a number out of range is. */
  whole?: boolean;
}

/**
 * A number box between − and +. A number typed outside [min, max] stays in the box, marked and
 * with the range beside it, and goes to `onReject`; the value goes back to what it was before
 * the typing began, so no prefix of it ("1" of "1.5") stays behind. An emptied box stays empty
 * while the person types, and shows that value again once they leave it. A value stored out of
 * range, from before the range or from the environment, still saves: a calm note beside it says
 * it is kept and what new values must be.
 */
export function NumberField({
  id,
  value,
  onChange,
  rejected,
  onReject,
  label,
  min = 0,
  max,
  step = 1,
  suffix,
  rangeUnit,
  whole = false,
}: NumberFieldProps): React.ReactElement {
  const [draft, setDraft] = React.useState(String(value));
  const [shown, setShown] = React.useState(value);
  if (value !== shown) {
    setShown(value);
    setDraft(String(value));
  }
  // The value when the person last came to the box: what an entry out of range falls back to.
  const before = React.useRef(value);

  const clamp = (n: number): number => Math.min(max, Math.max(min, n));
  const decimals = (String(step).split('.')[1] ?? '').length;
  // 0.6 + 0.01 is 0.6100000000000001 in floating point.
  const snap = (n: number): number => (decimals > 0 ? Number(n.toFixed(decimals)) : n);

  const errorId = React.useId();
  const outOfRange = rejected !== undefined;
  // A value stored out of range is not wrong: it saves as it is, so it is told calmly.
  const storedOutside = !outOfRange && (value < min || value > max);
  const noted = outOfRange || storedOutside;
  const text = rejected ?? draft;
  const span = `${min.toLocaleString('en')} to ${max.toLocaleString('en')}${rangeUnit !== undefined ? ` ${rangeUnit}` : ''}`;
  const note = storedOutside
    ? `${value.toLocaleString('en')} is kept. New values must be ${span}.`
    : `Enter a ${whole ? 'whole ' : ''}number from ${span}.`;

  const handleType = (raw: string): void => {
    if (raw === '') {
      if (outOfRange) onReject('');
      else setDraft('');
      return;
    }
    const parsed = Number(raw);
    if (Number.isNaN(parsed)) {
      setDraft(raw);
      return;
    }
    // The stored number typed back is no change, so it is taken as it is when left untouched.
    const refused = clamp(parsed) !== parsed || (whole && !Number.isInteger(parsed));
    if (refused && parsed !== before.current) {
      setDraft(String(before.current));
      onChange(before.current);
      onReject(raw);
      return;
    }
    setDraft(raw);
    if (outOfRange) onReject(null);
    onChange(parsed);
  };

  const stepTo = (next: number): void => {
    if (outOfRange) onReject(null);
    before.current = next;
    onChange(next);
  };

  return (
    <span className={styles['number-field']}>
      <span className={styles['number']}>
        <button
          type="button"
          className={styles['step']}
          aria-label={`Decrease ${label}`}
          disabled={value <= min}
          onClick={() => stepTo(clamp(snap(value - step)))}
        >
          <span aria-hidden="true">−</span>
        </button>
        <span className={styles['number-value']}>
          <input
            id={id}
            type="number"
            inputMode={decimals > 0 ? 'decimal' : 'numeric'}
            aria-label={label}
            aria-invalid={outOfRange ? 'true' : undefined}
            aria-describedby={noted ? errorId : undefined}
            value={text}
            min={min}
            max={max}
            step={step}
            onFocus={() => {
              if (!outOfRange) before.current = value;
            }}
            onBlur={() => {
              if (text !== '') return;
              setDraft(String(before.current));
              onChange(before.current);
              if (outOfRange) onReject(null);
            }}
            onChange={(event) => handleType(event.target.value)}
            className={styles['number-input']}
            style={{ width: `${Math.max(2, text.length) + 1}ch` }}
          />
          {suffix !== undefined && <span className={styles['suffix']}>{suffix}</span>}
        </span>
        <button
          type="button"
          className={styles['step']}
          aria-label={`Increase ${label}`}
          disabled={value >= max}
          onClick={() => stepTo(clamp(snap(value + step)))}
        >
          <span aria-hidden="true">+</span>
        </button>
      </span>
      {noted && (
        <span
          id={errorId}
          role={outOfRange ? 'alert' : undefined}
          className={styles[outOfRange ? 'number-error' : 'number-note']}
        >
          {note}
        </span>
      )}
    </span>
  );
}
