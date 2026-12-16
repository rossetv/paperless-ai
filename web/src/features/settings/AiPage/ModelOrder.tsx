import React from 'react';
import type { ProviderCatalogue } from '../../../api/types';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { cn } from '../../../lib/cn';
import { canAnimate, prefersReducedMotion, readDurationToken } from '../../../lib/motion';
import { modelLabel } from '../aiSummary';
import { ModelPicker } from './ModelPicker';
import type { ModelPickerProps, PickerOption } from './ModelPicker';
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
  /** A picker started or stopped holding a typed id not yet in the list, by the picker's id. */
  onHold?: ((pickerId: string, held: boolean) => void) | undefined;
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

/**
 * A model picker whose typed id is held until it is done, on Enter or when the focus leaves it,
 * so a half-typed id is never saved and a cleared one never drops the row. A pick from the list
 * is taken at once. While it holds an id it says so, so the screen counts it as unsaved.
 */
function HeldPicker({
  className,
  value,
  onCommit,
  onHold,
  ...picker
}: Omit<ModelPickerProps, 'onChange' | 'onType'> & {
  className: string | undefined;
  onCommit: (id: string) => void;
  onHold: ((held: boolean) => void) | undefined;
}): React.ReactElement {
  const [typed, setTyped] = React.useState<string | null>(null);
  const holding = typed !== null;
  const hold = React.useRef(onHold);
  hold.current = onHold;
  React.useEffect(() => {
    if (!holding) return undefined;
    hold.current?.(true);
    return () => hold.current?.(false);
  }, [holding]);
  const commit = (): void => {
    if (typed === null) return;
    setTyped(null);
    const id = typed.trim();
    if (id !== '' && id !== value) onCommit(id);
  };
  return (
    <span
      className={className}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) commit();
      }}
      onKeyDown={(event) => {
        if (event.key === 'Enter' && typed !== null) {
          event.preventDefault();
          commit();
        }
      }}
    >
      <ModelPicker
        {...picker}
        value={typed ?? value}
        onChange={(next) => {
          setTyped(null);
          onCommit(next);
        }}
        onType={setTyped}
      />
    </span>
  );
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
export function ModelOrder({ label, idBase, models: saved, options, placeholder, catalogue, onChange, onHold }: ModelOrderProps): React.ReactElement {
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

  const name = (id: string): string => modelLabel(catalogue, id);
  const place = (at: number, count: number): string => (at === 0 ? 'the main model' : `backup ${at} of ${count - 1}`);

  const snapshot = (): void => {
    before.current = new Map(keys.map((key) => [key, rows.current.get(key)?.getBoundingClientRect().top ?? 0]));
  };

  const move = (from: number, to: number): void => {
    const id = models[from];
    if (id === undefined || to < 0 || to >= models.length || to === from) return;
    snapshot();
    change(moved(models, from, to), moved(keys, from, to));
    setSaid(`${name(id)} is now ${place(to, models.length)}.`);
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
      setSaid(`${name(id)} is now ${place(drag.to, models.length)}.`);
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

  return (
    <div className={styles['order']}>
      <ol className={styles['list']} aria-label={`${label} models, in the order they are tried`}>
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
              className={cn(styles['row'], drag !== null && !dragged && styles['making-room'], dragged && styles['dragged'])}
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
              <HeldPicker
                className={styles['picker']}
                id={first ? idBase : `${idBase}-${i}`}
                label={first ? `${label} model` : `${label} backup ${i}`}
                value={model}
                options={options}
                placeholder={placeholder}
                onCommit={(next) => change(models.map((m, at) => (at === i ? next : m)), keys)}
                onHold={onHold === undefined ? undefined : (held) => onHold(first ? idBase : `${idBase}-${i}`, held)}
              />
              <span className={styles['actions']}>
                <button
                  type="button"
                  className={styles['action']}
                  aria-label={`Move ${name(model)} up`}
                  data-action="up"
                  aria-disabled={first}
                  onClick={() => move(i, i - 1)}
                >
                  <Icon name="arrow-up" size="small" />
                </button>
                <button
                  type="button"
                  className={styles['action']}
                  aria-label={`Move ${name(model)} down`}
                  aria-disabled={last}
                  onClick={() => move(i, i + 1)}
                >
                  <Icon name="arrow-down" size="small" />
                </button>
                {models.length > 1 && (
                  <button
                    type="button"
                    className={styles['action']}
                    aria-label={`Remove ${name(model)}`}
                    data-action="remove"
                    onClick={() => {
                      snapshot();
                      const left = keys.filter((_, at) => at !== i);
                      focusAfter.current = { key: left[i] ?? left[i - 1] ?? '' };
                      setSaid(`${name(model)} removed.`);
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
        <HeldPicker
          className={styles['new']}
          id={`${idBase}-new`}
          label={`${label} new backup`}
          value=""
          options={options}
          placeholder={placeholder}
          onCommit={(next) => {
            setAdding(false);
            change([...saved, next], [...(saved.length === 0 ? [] : keys), newKey()]);
          }}
          onHold={onHold === undefined ? undefined : (held) => onHold(`${idBase}-new`, held)}
        />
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
