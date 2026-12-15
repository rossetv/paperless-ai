import React from 'react';
import { cn } from '../../../lib/cn';
import field from '../../../components/primitives/Input/field.module.css';
import styles from './controls.module.css';

export interface TextFieldProps {
  /** The row's label points at this id. */
  id: string;
  /** The accessible name; the visible label is the row's. */
  label: string;
  value: string;
  onChange: (value: string) => void;
  type?: 'text' | 'password';
  placeholder?: string | undefined;
  /** A monospace face, for URLs, ids and keys. */
  mono?: boolean;
  onKeyDown?: (event: React.KeyboardEvent<HTMLInputElement>) => void;
  className?: string | undefined;
}

/** A one-line settings field: the app's dark well, with no browser correction of what is typed. */
export function TextField({
  id,
  label,
  value,
  onChange,
  type = 'text',
  placeholder,
  mono = false,
  onKeyDown,
  className,
}: TextFieldProps): React.ReactElement {
  return (
    <input
      id={id}
      type={type}
      aria-label={label}
      value={value}
      placeholder={placeholder}
      spellCheck={false}
      autoCapitalize="off"
      autoCorrect="off"
      autoComplete="off"
      onChange={(event) => onChange(event.target.value)}
      {...(onKeyDown !== undefined ? { onKeyDown } : {})}
      className={cn(field['control'], field['compact'], styles['text'], mono && styles['mono'], className)}
    />
  );
}
