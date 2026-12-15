import React from 'react';
import { FormField } from '../FormField/FormField';
import field from '../Input/field.module.css';
import { cn } from '../../../lib/cn';
import styles from './TextArea.module.css';

export interface TextAreaProps
  extends Omit<React.TextareaHTMLAttributes<HTMLTextAreaElement>, 'id' | 'className'> {
  /** The id: required for label association and accessible forms. */
  id: string;
  /** Visible label text above the field. Omit to label externally. */
  label?: string;
  hint?: string | undefined;
  /** Validation error message: also sets aria-invalid. */
  error?: string | undefined;
  className?: string;
}

/** A labelled multi-line text field with the same look as `Input`. */
export function TextArea({ id, label, hint, error, rows = 4, className, ...rest }: TextAreaProps): React.ReactElement {
  return (
    <FormField id={id} label={label} hint={hint} error={error} className={className}>
      {({ hasError, errorId }) => (
        <textarea
          id={id}
          rows={rows}
          aria-invalid={hasError ? 'true' : undefined}
          aria-describedby={errorId}
          className={cn(field['control'], styles['textarea'])}
          {...rest}
        />
      )}
    </FormField>
  );
}
