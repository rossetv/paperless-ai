import React from 'react';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { TextField } from './TextField';
import styles from './controls.module.css';

export interface ListFieldProps {
  /** The add box's id; the row's label points at it. */
  id: string;
  label: string;
  value: string[];
  onChange: (next: string[]) => void;
  /** The text shown for an item; the item itself then shows on hover. Defaults to the item. */
  itemLabel?: (item: string) => string;
  placeholder?: string;
}

/**
 * An ordered list: each entry numbered, moved up or down, or removed, and a box to add one.
 * Order matters for a model chain, which is tried top first.
 */
export function ListField({
  id,
  label,
  value,
  onChange,
  itemLabel = (item) => item,
  placeholder = 'Add a value',
}: ListFieldProps): React.ReactElement {
  const [draft, setDraft] = React.useState('');
  const listRef = React.useRef<HTMLOListElement>(null);

  const add = (): void => {
    const item = draft.trim();
    if (item === '') return;
    onChange([...value, item]);
    setDraft('');
  };

  const move = (index: number, by: -1 | 1): void => {
    const next = [...value];
    const target = index + by;
    const a = next[index];
    const b = next[target];
    if (a === undefined || b === undefined) return;
    next[index] = b;
    next[target] = a;
    onChange(next);
  };

  // A move to either end disables the button pressed, and a removal takes it away; focus goes
  // to the item's other move button, or to the add box, rather than falling to the page.
  const focusAfter = (selector: string): void => {
    requestAnimationFrame(() => {
      const target = listRef.current?.querySelector<HTMLElement>(selector) ?? document.getElementById(id);
      target?.focus();
    });
  };

  return (
    <div className={styles['list']}>
      {value.length > 0 && (
        <ol ref={listRef} className={styles['list-items']} aria-label={`${label} items`}>
          {value.map((item, index) => {
            const name = itemLabel(item);
            return (
              <li key={item} className={styles['list-item']}>
                <span className={styles['list-number']} aria-hidden="true">
                  {index + 1}
                </span>
                <span className={styles['list-text']} {...(name !== item ? { title: item } : {})}>
                  {name}
                </span>
                <button
                  type="button"
                  className={styles['icon-button']}
                  aria-label={`Move ${name} up`}
                  disabled={index === 0}
                  onClick={() => {
                    move(index, -1);
                    if (index === 1) focusAfter(`[aria-label="Move ${CSS.escape(name)} down"]`);
                  }}
                >
                  <Icon name="chevron-up" size="small" />
                </button>
                <button
                  type="button"
                  className={styles['icon-button']}
                  aria-label={`Move ${name} down`}
                  disabled={index === value.length - 1}
                  onClick={() => {
                    move(index, 1);
                    if (index === value.length - 2) focusAfter(`[aria-label="Move ${CSS.escape(name)} up"]`);
                  }}
                >
                  <Icon name="chevron-down" size="small" />
                </button>
                <button
                  type="button"
                  className={styles['icon-button']}
                  aria-label={`Remove ${name}`}
                  onClick={() => {
                    onChange(value.filter((_, i) => i !== index));
                    focusAfter(`li:nth-child(${Math.min(index + 1, value.length - 1)}) [aria-label^="Remove"]`);
                  }}
                >
                  <Icon name="close" size="small" />
                </button>
              </li>
            );
          })}
        </ol>
      )}
      <div className={styles['list-add']}>
        <TextField
          id={id}
          label={label}
          value={draft}
          placeholder={placeholder}
          mono
          onChange={setDraft}
          onKeyDown={(event) => {
            if (event.key !== 'Enter') return;
            event.preventDefault();
            add();
          }}
          className={styles['list-input']}
        />
        <button
          type="button"
          className={styles['add']}
          disabled={draft.trim() === ''}
          onClick={() => {
            add();
            document.getElementById(id)?.focus();
          }}
        >
          Add
        </button>
      </div>
    </div>
  );
}
