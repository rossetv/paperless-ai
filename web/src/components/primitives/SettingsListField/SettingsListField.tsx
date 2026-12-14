import React from 'react';
import { cn } from '../../../lib/cn';
import styles from './SettingsListField.module.css';

export interface SettingsListFieldProps {
  /** Element id — the settings Row associates its label with this via htmlFor. */
  id: string;
  /** Accessible name. Set as aria-label on the add input; the visible label is on the Row. */
  label: string;
  /** The current list of values. Controlled. */
  value: string[];
  /** Called with the updated array whenever an item is added, removed, or reordered. */
  onChange: (next: string[]) => void;
  /** The text shown for an item; the item itself then shows on hover. Defaults to the item. */
  itemLabel?: (item: string) => string;
  /** Placeholder for the add-item input. */
  placeholder?: string;
  /** When true the field is shown but cannot be edited. */
  disabled?: boolean;
  className?: string;
}

/**
 * Pill-list field: numbered, reorderable pills with remove buttons, plus an
 * inline input to add an entry. The visible label lives on the enclosing `Row`.
 */
export function SettingsListField({
  id,
  label,
  value,
  onChange,
  itemLabel = (item) => item,
  placeholder = 'Add a value…',
  disabled = false,
  className,
}: SettingsListFieldProps): React.ReactElement {
  const [draft, setDraft] = React.useState('');
  const inputRef = React.useRef<HTMLInputElement>(null);

  function addItem(): void {
    const trimmed = draft.trim();
    if (trimmed === '' || disabled) return;
    onChange([...value, trimmed]);
    setDraft('');
    // Add disables itself once the draft is empty; without this, focus would fall to the page.
    inputRef.current?.focus();
  }

  function removeItem(index: number): void {
    if (disabled) return;
    onChange(value.filter((_, i) => i !== index));
  }

  function moveItem(index: number, direction: -1 | 1): void {
    if (disabled) return;
    const next = [...value];
    const target = index + direction;
    if (target < 0 || target >= next.length) return;
    [next[index], next[target]] = [next[target]!, next[index]!];
    onChange(next);
  }

  function handleKeyDown(event: React.KeyboardEvent<HTMLInputElement>): void {
    if (event.key === 'Enter') {
      event.preventDefault();
      addItem();
    }
  }

  return (
    <div className={cn(styles['wrapper'], className)}>
      {value.length > 0 && (
        <ol className={styles['pill-list']} aria-label={`${label} items`}>
          {value.map((item, index) => {
            const name = itemLabel(item);
            return (
              // key={item} not key={index}: the list is reorderable, so
              // positional keys cause React to mis-associate DOM/state on swap.
              // Duplicates are not supported by this field — each entry is a
              // distinct string value, making the item itself a stable key.
              <li key={item} className={styles['pill']}>
                <span className={styles['pill-number']}>{index + 1}</span>
                <span className={styles['pill-text']} {...(name !== item ? { title: item } : {})}>
                  {name}
                </span>
                <div className={styles['pill-actions']}>
                  <button
                    type="button"
                    className={styles['order-button']}
                    aria-label={`Move ${name} up`}
                    disabled={disabled || index === 0}
                    onClick={() => moveItem(index, -1)}
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    className={styles['order-button']}
                    aria-label={`Move ${name} down`}
                    disabled={disabled || index === value.length - 1}
                    onClick={() => moveItem(index, 1)}
                  >
                    ↓
                  </button>
                  <button
                    type="button"
                    className={styles['remove-button']}
                    aria-label={`Remove ${name}`}
                    disabled={disabled}
                    onClick={() => removeItem(index)}
                  >
                    ×
                  </button>
                </div>
              </li>
            );
          })}
        </ol>
      )}
      <div className={styles['add-row']}>
        <input
          ref={inputRef}
          id={id}
          type="text"
          aria-label={label}
          value={draft}
          placeholder={placeholder}
          disabled={disabled}
          spellCheck={false}
          className={styles['add-input']}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={handleKeyDown}
        />
        <button
          type="button"
          className={styles['add-button']}
          disabled={disabled || draft.trim() === ''}
          onClick={addItem}
        >
          Add
        </button>
      </div>
    </div>
  );
}
