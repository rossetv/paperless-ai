import React from 'react';
import { cn } from '../../../lib/cn';
import styles from './FormField.module.css';

/** The aria wiring a `FormField` hands to its control. */
export interface FieldControlProps {
  /** Whether the field is currently showing a validation error. */
  hasError: boolean;
  /** Ids of the hint and error elements, space-separated, or undefined when there are none. */
  errorId: string | undefined;
}

export interface FormFieldProps {
  /** The control id: wires the `<label htmlFor>`, the hint and the error message. */
  id: string;
  /**
   * Visible label text. Omit to label the control externally; declared
   * `| undefined` so a control can forward its own optional `label` straight
   * through under `exactOptionalPropertyTypes`.
   */
  label?: string | undefined;
  /** A line under the field that says what goes in it. */
  hint?: string | undefined;
  /** Validation error message. When set, it replaces the hint and is announced. */
  error?: string | undefined;
  /** The control, as a render function receiving the aria wiring. */
  children: (control: FieldControlProps) => React.ReactNode;
  className?: string | undefined;
}

/**
 * Labelled form-control scaffolding: the label above, the control, and a hint
 * or a `role="alert"` error below. The aria wiring reaches the control through
 * render-prop children.
 */
export function FormField({ id, label, hint, error, children, className }: FormFieldProps): React.ReactElement {
  const hasError = error !== undefined && error !== '';
  const hasHint = !hasError && hint !== undefined && hint !== '';
  const describedBy = hasError ? `${id}-error` : hasHint ? `${id}-hint` : undefined;

  return (
    <div className={cn(styles['field'], className)}>
      {label !== undefined && (
        <label htmlFor={id} className={styles['label']}>
          {label}
        </label>
      )}
      {children({ hasError, errorId: describedBy })}
      {hasHint && (
        <span id={`${id}-hint`} className={styles['hint']}>
          {hint}
        </span>
      )}
      {hasError && (
        <span id={`${id}-error`} className={styles['error']} role="alert">
          {error}
        </span>
      )}
    </div>
  );
}
