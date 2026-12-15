import React from 'react';
import { FormField } from '../../../components/primitives/FormField/FormField';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { IconButton } from '../../../components/primitives/IconButton/IconButton';
import field from '../../../components/primitives/Input/field.module.css';
import { cn } from '../../../lib/cn';
import styles from './PasswordInput.module.css';

export interface PasswordInputProps
  extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'id' | 'type' | 'className'> {
  id: string;
  label: string;
  hint?: string | undefined;
  error?: string | undefined;
}

/** A labelled password or secret field with a button that shows what was typed. */
export function PasswordInput({ id, label, hint, error, disabled, ...rest }: PasswordInputProps): React.ReactElement {
  const [shown, setShown] = React.useState(false);
  return (
    <FormField id={id} label={label} hint={hint} error={error}>
      {({ hasError, errorId }) => (
        <div className={styles['wrap']}>
          <input
            id={id}
            type={shown ? 'text' : 'password'}
            aria-invalid={hasError ? 'true' : undefined}
            aria-describedby={errorId}
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            disabled={disabled}
            className={cn(field['control'], styles['input'])}
            {...rest}
          />
          <IconButton
            label={shown ? `Hide ${label.toLowerCase()}` : `Show ${label.toLowerCase()}`}
            size="small"
            disabled={disabled}
            onClick={() => setShown((value) => !value)}
            className={styles['toggle'] ?? ''}
          >
            <Icon name={shown ? 'eye-off' : 'eye'} size="small" />
          </IconButton>
        </div>
      )}
    </FormField>
  );
}
