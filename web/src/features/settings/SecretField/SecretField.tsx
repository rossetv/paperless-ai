import React, { useState } from 'react';
import { cn } from '../../../lib/cn';
import { TextField } from '../controls/TextField';
import styles from './SecretField.module.css';

export interface SecretFieldProps {
  /** The settings row's label points at this id. */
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
 * The backend only ever sends a mask, so a stored secret starts locked on it, shown as dots, and
 * reports `null`. "Replace" switches to an empty box whose keystrokes are reported as the new
 * secret; "Cancel" restores the mask and reports `null` again, so an untouched secret is never
 * sent. With no secret stored the box is empty and says so.
 *
 * A value from the screen other than the one last reported (a Discard, or a save) starts the
 * field over from that value.
 */
export function SecretField({ id, label, maskedValue, onChange, className }: SecretFieldProps): React.ReactElement {
  const [replacing, setReplacing] = useState(false);
  const [revealed, setRevealed] = useState(false);
  const [draft, setDraft] = useState('');
  const [stored, setStored] = useState(maskedValue !== '');
  const [shown, setShown] = useState(maskedValue);
  const [reported, setReported] = useState<string | null>(null);
  // Focus follows Replace and Cancel, whose button goes away as it is pressed.
  const [focusNext, setFocusNext] = useState<'input' | 'replace' | null>(null);
  const rootRef = React.useRef<HTMLDivElement>(null);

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

  React.useEffect(() => {
    if (focusNext === null) return;
    setFocusNext(null);
    const target =
      focusNext === 'input'
        ? document.getElementById(id)
        : rootRef.current?.querySelector<HTMLElement>('[data-replace]');
    target?.focus();
  }, [focusNext, id]);

  const report = (value: string | null): void => {
    setReported(value);
    onChange(value);
  };

  const startReplace = (): void => {
    setReplacing(true);
    setRevealed(false);
    setDraft('');
    report('');
    setFocusNext('input');
  };

  const cancelReplace = (): void => {
    setReplacing(false);
    setRevealed(false);
    setDraft('');
    report(null);
    setFocusNext('replace');
  };

  const handleType = (value: string): void => {
    setDraft(value);
    report(value);
  };

  const editing = replacing || !stored;

  return (
    <div ref={rootRef} className={cn(styles['field'], className)}>
      {editing ? (
        <span className={styles['box']}>
          <TextField
            id={id}
            label={label}
            mono
            type={revealed ? 'text' : 'password'}
            placeholder={stored ? 'Paste the new value' : 'Not set'}
            value={draft}
            onChange={handleType}
            className={styles['input']}
          />
          <button
            type="button"
            className={styles['reveal']}
            aria-pressed={revealed}
            onClick={() => setRevealed((r) => !r)}
          >
            Show
          </button>
        </span>
      ) : (
        // A read-only password box: the mask reads as dots and is never editable.
        <input
          id={id}
          type="password"
          aria-label={label}
          readOnly
          value={maskedValue}
          className={styles['masked']}
        />
      )}
      {stored && (
        <button
          type="button"
          className={styles['action']}
          onClick={replacing ? cancelReplace : startReplace}
          {...(replacing ? {} : { 'data-replace': '' })}
        >
          {replacing ? 'Cancel' : 'Replace'}
        </button>
      )}
    </div>
  );
}
