import React from 'react';
import type { ProviderCatalogue } from '../../../api/types';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { cn } from '../../../lib/cn';
import { canAnimate, prefersReducedMotion, readDurationToken } from '../../../lib/motion';
import { modelLabel } from '../aiSummary';
import { ModelPicker } from './ModelPicker';
import type { PickerOption } from './ModelPicker';
import styles from './ModelOrder.module.css';

export interface ModelOrderProps {
  /** The job's name, which every control's name starts with. */
  label: string;
  /** The main model's picker id; each backup's adds its place. */
  idBase: string;
  models: readonly string[];
  options: readonly PickerOption[];
  placeholder: string;
  catalogue: ProviderCatalogue | undefined;
  onChange: (next: string[]) => void;
}

function moved<T>(list: readonly T[], from: number, to: number): T[] {
  const next = [...list];
  const [item] = next.splice(from, 1);
  if (item !== undefined) next.splice(to, 0, item);
  return next;
}

interface Drag {
  from: number;
  to: number;
  startY: number;
  dy: number;
  /** Where each row sat when the drag began, and how far a row moves to make room. */
  tops: number[];
  heights: number[];
  step: number;
}

function GripIcon(): React.ReactElement {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" className={styles['grip']}>
      {[8, 12, 16].flatMap((y) => [9, 15].map((x) => <circle key={`${x}-${y}`} cx={x} cy={y} r="1.4" />))}
    </svg>
  );
}

/**
 * A job's models in the order they are tried: the first is the main one, the rest its backups.
 * A row moves by its handle (mouse or touch) or by its up and down buttons; each move is said
 * aloud, and the rows slide to their new places.
 */
export function ModelOrder({ label, idBase, models: saved, options, placeholder, catalogue, onChange }: ModelOrderProps): React.ReactElement {
  // With no model at all, the main model's picker still shows, empty.
  const models = saved.length === 0 ? [''] : saved;
  // Each row keeps its key while its model is edited or moved, so a typed id keeps its focus.
  const nextKey = React.useRef(0);
  const keyList = React.useRef<string[]>([]);
  const pending = React.useRef<string[] | null>(null);
  const newKey = (): string => `row-${(nextKey.current += 1)}`;
  if (pending.current !== null && pending.current.length === models.length) keyList.current = pending.current;
  else if (keyList.current.length !== models.length) keyList.current = models.map(newKey);
  pending.current = null;
  const keys = keyList.current;
  const change = (next: string[], nextKeys: string[]): void => {
    pending.current = nextKeys;
    onChange(next);
  };
  const rows = React.useRef(new Map<string, HTMLLIElement>());
  // Where each row was on screen just before a move, so it can slide from there.
  const before = React.useRef<Map<string, number> | null>(null);
  const [drag, setDrag] = React.useState<Drag | null>(null);
  const [said, setSaid] = React.useState('');
  const [adding, setAdding] = React.useState(false);

  /** A model by its name, or a row with no id yet by its place. */
  const name = (id: string, at: number): string =>
    id.trim() !== '' ? modelLabel(catalogue, id) : at === 0 ? 'empty main model' : `empty backup ${at}`;
  /** The same, to begin a sentence with. */
  const spoken = (id: string, at: number): string => {
    const said = name(id, at);
    return id.trim() !== '' ? said : said.charAt(0).toUpperCase() + said.slice(1);
  };
  const place = (at: number, count: number): string => (at === 0 ? 'the main model' : `backup ${at} of ${count - 1}`);

  const snapshot = (): void => {
    before.current = new Map(keys.map((key) => [key, rows.current.get(key)?.getBoundingClientRect().top ?? 0]));
  };

  const move = (from: number, to: number): void => {
    const id = models[from];
    if (id === undefined || to < 0 || to >= models.length || to === from) return;
    snapshot();
    change(moved(models, from, to), moved(keys, from, to));
    setSaid(`${spoken(id, from)} is now ${place(to, models.length)}.`);
  };

  // A backup begun by typing in the new backup's box: its own box takes the focus, caret at the end.
  const typeInto = React.useRef<string | null>(null);
  React.useLayoutEffect(() => {
    const key = typeInto.current;
    typeInto.current = null;
    // A listed id pasted whole shows as a pick in the list, with no box to type in.
    const row = key === null ? undefined : rows.current.get(key);
    const box = row?.querySelector('input') ?? row?.querySelector('select');
    if (box == null) return;
    box.focus();
    if (box instanceof HTMLInputElement) box.setSelectionRange(box.value.length, box.value.length);
  });

  // Closing the new backup's picker without adding hands the focus back to adding one.
  const cancelled = React.useRef(false);
  React.useLayoutEffect(() => {
    if (!cancelled.current) return;
    cancelled.current = false;
    addRef.current?.focus();
  });
  const cancelAdding = (): void => {
    cancelled.current = true;
    setAdding(false);
  };

  // Where the focus goes once a removed row is gone: the Remove that took its place, or adding one.
  const focusAfter = React.useRef<{ key: string } | null>(null);
  const addRef = React.useRef<HTMLButtonElement>(null);
  React.useLayoutEffect(() => {
    const after = focusAfter.current;
    focusAfter.current = null;
    if (after === null) return;
    const row = rows.current.get(after.key);
    const target =
      row?.querySelector<HTMLElement>('[data-action="remove"]') ??
      addRef.current ??
      document.getElementById(`${idBase}-new`) ??
      row?.querySelector<HTMLElement>('select, input, button');
    target?.focus();
  });

  React.useLayoutEffect(() => {
    const from = before.current;
    before.current = null;
    if (from === null || !canAnimate() || prefersReducedMotion()) return;
    const root = getComputedStyle(document.documentElement);
    const options: KeyframeAnimationOptions = {
      duration: readDurationToken('--duration-standard', 240),
      easing: root.getPropertyValue('--easing-out').trim() || 'ease-out',
    };
    for (const [key, top] of from) {
      const row = rows.current.get(key);
      const shift = row === undefined ? 0 : top - row.getBoundingClientRect().top;
      if (row !== undefined && Math.abs(shift) >= 1) {
        row.animate([{ transform: `translateY(${shift}px)` }, { transform: 'translateY(0)' }], options);
      }
    }
  });

  const startDrag = (event: React.PointerEvent<HTMLElement>, from: number): void => {
    if (event.button !== 0 || models.length < 2) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    // The handle takes no focus; without this the focus stays where it was, and the page would
    // scroll back to it once the move makes the settings unsaved.
    rows.current.get(keys[from] ?? '')?.querySelector<HTMLElement>('[data-action="up"]')?.focus({ preventScroll: true });
    const rects = keys.map((key) => rows.current.get(key)?.getBoundingClientRect());
    const tops = rects.map((rect) => rect?.top ?? 0);
    const heights = rects.map((rect) => rect?.height ?? 0);
    const gap = tops.length > 1 ? (tops[1] ?? 0) - (tops[0] ?? 0) - (heights[0] ?? 0) : 0;
    setDrag({ from, to: from, startY: event.clientY, dy: 0, tops, heights, step: (heights[from] ?? 0) + gap });
  };

  const followDrag = (event: React.PointerEvent<HTMLElement>): void => {
    if (drag === null) return;
    const dy = event.clientY - drag.startY;
    const centre = (drag.tops[drag.from] ?? 0) + (drag.heights[drag.from] ?? 0) / 2 + dy;
    let to = drag.from;
    drag.tops.forEach((top, i) => {
      const middle = top + (drag.heights[i] ?? 0) / 2;
      if (i < drag.from && centre < middle) to = Math.min(to, i);
      if (i > drag.from && centre > middle) to = Math.max(to, i);
    });
    setDrag({ ...drag, dy, to });
  };

  const endDrag = (commit: boolean): void => {
    if (drag === null) return;
    snapshot();
    setDrag(null);
    const id = models[drag.from];
    if (commit && drag.to !== drag.from && id !== undefined) {
      change(moved(models, drag.from, drag.to), moved(keys, drag.from, drag.to));
      setSaid(`${spoken(id, drag.from)} is now ${place(drag.to, models.length)}.`);
    }
  };

  /** Where a row is drawn while another is dragged: the dragged one under the pointer, the rest out of its way. */
  const offset = (i: number): number => {
    if (drag === null) return 0;
    if (i === drag.from) return drag.dy;
    if (drag.from < i && i <= drag.to) return -drag.step;
    if (drag.to <= i && i < drag.from) return drag.step;
    return 0;
  };

  // Backups with no model drawn show their place; the column is as wide as the longest.
  const labelChars = models.reduce((widest, model, i) => (i > 0 && model.trim() === '' ? Math.max(widest, `Backup ${i}`.length) : widest), 0);

  return (
    <div className={styles['order']}>
      <ol className={styles['list']} style={labelChars === 0 ? undefined : ({ '--place': `calc(${labelChars} * 0.6 * var(--font-size-footnote))` } as React.CSSProperties)} aria-label={`${label} models, in the order they are tried`}>
        {models.map((model, i) => {
          const key = keys[i] ?? model;
          const dragged = drag?.from === i;
          const shift = offset(i);
          const first = i === 0;
          const last = i === models.length - 1;
          return (
            <li
              key={key}
              ref={(el) => {
                if (el === null) rows.current.delete(key);
                else rows.current.set(key, el);
              }}
              className={cn(styles['row'], !first && model.trim() === '' && styles['row-empty'], drag !== null && !dragged && styles['making-room'], dragged && styles['dragged'])}
              style={shift === 0 ? undefined : { transform: `translateY(${shift}px)` }}
            >
              <span
                className={cn(styles['handle'], models.length < 2 && styles['handle-idle'])}
                aria-hidden="true"
                data-drag-handle=""
                onPointerDown={(event) => startDrag(event, i)}
                onPointerMove={followDrag}
                onPointerUp={() => endDrag(true)}
                onPointerCancel={() => endDrag(false)}
              >
                <GripIcon />
              </span>
              <span className={cn(styles['place'], first ? styles['place-main'] : styles['place-backup'])}>{first ? 'Main' : `Backup ${i}`}</span>
              <span className={styles['picker']}>
                <ModelPicker
                  id={first ? idBase : `${idBase}-${i}`}
                  label={first ? `${label} model` : `${label} backup ${i}`}
                  value={model}
                  options={options}
                  placeholder={placeholder}
                  onChange={(next) => change(models.map((m, at) => (at === i ? next : m)), keys)}
                />
                {model.trim() === '' && saved.length > 0 && (
                  <span className={styles['missing']}>
                    {first && models.length === 1 ? 'Enter a model id.' : `Enter a model id, or remove this ${first ? 'model' : 'backup'}.`}
                  </span>
                )}
              </span>
              <span className={styles['actions']}>
                <button
                  type="button"
                  className={styles['action']}
                  aria-label={`Move ${name(model, i)} up`}
                  data-action="up"
                  aria-disabled={first}
                  onClick={() => move(i, i - 1)}
                >
                  <Icon name="arrow-up" size="small" />
                </button>
                <button
                  type="button"
                  className={styles['action']}
                  aria-label={`Move ${name(model, i)} down`}
                  aria-disabled={last}
                  onClick={() => move(i, i + 1)}
                >
                  <Icon name="arrow-down" size="small" />
                </button>
                {models.length > 1 && (
                  <button
                    type="button"
                    className={styles['action']}
                    aria-label={`Remove ${name(model, i)}`}
                    data-action="remove"
                    onClick={() => {
                      snapshot();
                      const left = keys.filter((_, at) => at !== i);
                      focusAfter.current = { key: left[i] ?? left[i - 1] ?? '' };
                      setSaid(`${spoken(model, i)} removed.`);
                      change(
                        models.filter((_, at) => at !== i),
                        keys.filter((_, at) => at !== i),
                      );
                    }}
                  >
                    <Icon name="close" size="small" />
                  </button>
                )}
              </span>
            </li>
          );
        })}
      </ol>
      {adding ? (
        <div
          className={styles['new']}
          onKeyDown={(event) => {
            if (event.key === 'Escape' && !event.nativeEvent.isComposing) cancelAdding();
          }}
        >
          <ModelPicker
            id={`${idBase}-new`}
            label={`${label} new backup`}
            value=""
            options={options}
            placeholder={placeholder}
            onChange={(next) => {
              setAdding(false);
              change([...saved, next], [...(saved.length === 0 ? [] : keys), newKey()]);
            }}
            onType={(next) => {
              // The first letter makes it a backup of its own, its box taking the typing on.
              const key = newKey();
              setAdding(false);
              typeInto.current = key;
              change([...saved, next], [...(saved.length === 0 ? [] : keys), key]);
            }}
          />
          <button type="button" className={styles['cancel']} onClick={cancelAdding}>
            Cancel
          </button>
        </div>
      ) : (
        <button ref={addRef} type="button" className={styles['add']} onClick={() => setAdding(true)}>
          <Icon name="plus" size="small" />
          Add a backup
        </button>
      )}
      <p role="status" className="visually-hidden">
        {said}
      </p>
    </div>
  );
}
