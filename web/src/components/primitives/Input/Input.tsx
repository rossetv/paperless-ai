import React from 'react';
import { cn } from '../../../lib/cn';
import { FormField } from '../FormField/FormField';
import field from './field.module.css';

export interface InputProps
  extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'id' | 'type' | 'size' | 'className'> {
  /** The id: required for label association and accessible forms. */
  id: string;
  /** Visible label text above the field. Omit to label externally. */
  label?: string;
  type?: 'text' | 'email' | 'password' | 'search' | 'tel' | 'url' | 'number' | 'date';
  /** A line under the field that says what goes in it. */
  hint?: string | undefined;
  /** Validation error message: also sets aria-invalid. */
  error?: string | undefined;
  /** 36px instead of 40px, for a field inside a settings row. */
  compact?: boolean;
  /** Accepted for older callers and ignored: the app has one, dark, surface. */
  surface?: 'light' | 'dark';
  className?: string;
}

/** A labelled text field: a dark well with a faint edge that turns amber on focus. */
export function Input({
  id,
  label,
  type = 'text',
  hint,
  error,
  compact = false,
  surface: _surface,
  className,
  ...rest
}: InputProps): React.ReactElement {
  return (
    <FormField id={id} label={label} hint={hint} error={error} className={className}>
      {({ hasError, errorId }) => (
        <input
          id={id}
          type={type}
          aria-invalid={hasError ? 'true' : undefined}
          aria-describedby={errorId}
          className={cn(field['control'], compact && field['compact'])}
          {...rest}
        />
      )}
    </FormField>
  );
}
