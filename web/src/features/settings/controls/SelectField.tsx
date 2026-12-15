import React from 'react';
import { cn } from '../../../lib/cn';
import { Icon } from '../../../components/primitives/Icon/Icon';
import field from '../../../components/primitives/Input/field.module.css';
import styles from './controls.module.css';

export interface SelectFieldProps {
  id: string;
  /** The accessible name; the visible label is the row's. */
  label: string;
  value: string;
  options: readonly { value: string; label: string }[];
  onChange: (value: string) => void;
}

/**
 * A native dropdown in the field look: the phone's own picker opens from it. A value the options
 * do not list, such as a model id typed elsewhere, is shown first rather than silently dropped.
 */
export function SelectField({ id, label, value, options, onChange }: SelectFieldProps): React.ReactElement {
  const all = options.some((option) => option.value === value) ? options : [{ value, label: value }, ...options];
  return (
    <span className={styles['select']}>
      <select
        id={id}
        aria-label={label}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className={cn(field['control'], field['compact'], styles['select-control'])}
      >
        {all.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      <Icon name="chevron-down" size="small" className={styles['select-chevron']} />
    </span>
  );
}
