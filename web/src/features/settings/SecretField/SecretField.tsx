import React, { useState } from 'react';
import { cn } from '../../../lib/cn';
import { SettingsTextField } from '../../../components/primitives/SettingsTextField/SettingsTextField';
import styles from './SecretField.module.css';

export interface SecretFieldProps {
  /** The settings Row associates its label via htmlFor. */
  id: string;
  label: string;
  /**
   * The field's value on the screen: the server's MASK of a stored secret (never the real value),
   * empty when none is stored, or what has been typed since.
   */
  maskedValue: string;
  /**
   * Receives the new secret being typed, or `null` when the user is not changing this key
   * (initially and after Cancel); the screen omits a `null` key from the PUT body.
   */
  onChange: (value: string | null) => void;
  className?: string;
}

/**
 * The control for a secret configuration key.
 *
 * The backend only ever sends a mask, so a stored secret starts locked on it and reports `null`.
 * "Replace" switches to an empty input whose keystrokes are reported as the new secret;
 * "Cancel" restores the mask and reports `null` again. An untouched field therefore never
 * reports a string, which lets the screen omit an unchanged secret from the save payload.
 * With no secret stored there is nothing to replace: the field is a plain input.
 *
 * A value from the screen other than the one last reported (a Discard, or a save) starts the
 * field over from that value.
 */
export function SecretField({
  id,
  label,
  maskedValue,
  onChange,
  className,
}: SecretFieldProps): React.ReactElement {
  const [replacing, setReplacing] = useState(false);
  const [revealed, setRevealed] = useState(false);
  const [draft, setDraft] = useState('');
  const [stored, setStored] = useState(maskedValue !== '');
  const [shown, setShown] = useState(maskedValue);
  const [reported, setReported] = useState<string | null>(null);

  if (maskedValue !== shown) {
    setShown(maskedValue);
    if (maskedValue !== reported) {
      setReplacing(false);
      setRevealed(false);
      setDraft('');
      setStored(maskedValue !== '');
      setReported(null);
    }
  }

  const report = (value: string | null): void => {
    setReported(value);
    onChange(value);
  };

  const startReplace = (): void => {
    setReplacing(true);
    setRevealed(false);
    setDraft('');
    report('');
  };

  const cancelReplace = (): void => {
    setReplacing(false);
    setRevealed(false);
    setDraft('');
    report(null);
  };

  const handleType = (value: string): void => {
    setDraft(value);
    report(value);
  };

  const editing = replacing || !stored;

  return (
    <div className={cn(styles['field'], className)}>
      <SettingsTextField
        id={id}
        label={label}
        mono
        className={styles['input']!}
        value={editing ? draft : maskedValue}
        readOnly={!editing}
        type={editing && !revealed ? 'password' : 'text'}
        onChange={handleType}
        suffix={
          editing ? (
            <button
              type="button"
              className={styles['reveal']}
              aria-pressed={revealed}
              onClick={() => setRevealed((r) => !r)}
            >
              {revealed ? 'Hide' : 'Reveal'}
            </button>
          ) : undefined
        }
      />
      {!stored ? null : replacing ? (
        <button
          type="button"
          className={styles['btn-ghost']}
          onClick={cancelReplace}
        >
          Cancel
        </button>
      ) : (
        <button
          type="button"
          className={styles['btn-ghost']}
          onClick={startReplace}
        >
          Replace
        </button>
      )}
    </div>
  );
}
