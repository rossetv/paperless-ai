import React from 'react';
import { cn } from '../../../lib/cn';
import { Icon } from '../Icon/Icon';
import styles from './Checkbox.module.css';

export interface CheckboxProps
  extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'type' | 'onChange' | 'className' | 'children'> {
  checked: boolean;
  onChange: (checked: boolean) => void;
  /** Visible label beside the box. */
  children: React.ReactNode;
  /** A second, quieter line under the label. */
  description?: React.ReactNode;
  className?: string | undefined;
}

/** A native checkbox drawn as a rounded amber box, with its label beside it. */
export function Checkbox({
  checked,
  onChange,
  children,
  description,
  className,
  ...rest
}: CheckboxProps): React.ReactElement {
  return (
    <label className={cn(styles['checkbox'], className)}>
      <span className={styles['box-wrap']}>
        <input
          type="checkbox"
          className={styles['input']}
          checked={checked}
          onChange={(event) => onChange(event.target.checked)}
          {...rest}
        />
        <span className={styles['box']} aria-hidden="true">
          <Icon name="check" size="small" className={styles['tick']} />
        </span>
      </span>
      <span className={styles['text']}>
        <span>{children}</span>
        {description !== undefined && <span className={styles['description']}>{description}</span>}
      </span>
    </label>
  );
}
