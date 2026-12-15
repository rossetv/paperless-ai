import React, { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Icon } from '../../primitives/Icon/Icon';
import { cn } from '../../../lib/cn';
import { isPhoneViewport, playExit, usePresence } from '../../../lib/motion';
import glass from '../../../styles/glass.module.css';
import motion from '../../../styles/motion.module.css';
import styles from './Menu.module.css';

export interface MenuItem {
  id: string;
  label: string;
  /** A count at the end of the row, such as how many documents a filter matches. */
  count?: number;
  disabled?: boolean;
}

/** What the trigger must spread onto its button. */
export interface MenuTriggerProps {
  ref: React.RefObject<HTMLButtonElement | null>;
  'aria-haspopup': 'menu';
  'aria-expanded': boolean;
  'aria-controls': string | undefined;
  onClick: () => void;
  onKeyDown: (event: React.KeyboardEvent) => void;
}

export interface MenuProps {
  /** The menu's accessible name, such as "Sort by". */
  label: string;
  /** A small heading inside the menu; usually the same words as `label`. */
  title?: string;
  /** Content above the items that is not an item, such as who is signed in. */
  header?: React.ReactNode;
  items: ReadonlyArray<MenuItem>;
  /** The chosen item of a pick-one menu; its row gets a check. Leave out for a menu of actions. */
  selected?: string;
  onSelect: (id: string) => void;
  /** Open above the trigger (for a bar at the bottom) or below it. Defaults to below. */
  placement?: 'below' | 'above';
  /** Renders the trigger button; spread the props onto it. */
  renderTrigger: (props: MenuTriggerProps) => React.ReactElement;
  className?: string | undefined;
}

const EDGE = 12;
const GAP = 10;

interface Position {
  left: number;
  top?: number;
  bottom?: number;
  origin: string;
}

function exitMenu(element: HTMLDivElement, signal: AbortSignal): Promise<void> {
  const sheet = element.querySelector<HTMLElement>('[data-sheet]');
  if (sheet) {
    return Promise.all([
      playExit(element.querySelector('[data-scrim]'), [{ opacity: 1 }, { opacity: 0 }], signal),
      playExit(sheet, [{ transform: 'none' }, { transform: 'translateY(100%)' }], signal),
    ]).then(() => undefined);
  }
  return playExit(element, [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'scale(0.86)' }], signal);
}

/**
 * A menu button: the trigger opens a glass menu that grows from it, or a sheet
 * from the bottom edge on a phone. Focus moves into the menu on open (to the
 * chosen item, if any); Arrow keys, Home and End move between items; a pick or
 * Escape closes it and returns focus to the trigger. Tab and an outside
 * pointer-down close it too.
 */
export function Menu({
  label,
  title,
  header,
  items,
  selected,
  onSelect,
  placement = 'below',
  renderTrigger,
  className,
}: MenuProps): React.ReactElement {
  const [open, setOpen] = useState(false);
  const [asSheet, setAsSheet] = useState(false);
  const [position, setPosition] = useState<Position | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuId = useId();
  const exit = useCallback(exitMenu, []);
  const { present, leaving, ref: layerRef } = usePresence<HTMLDivElement>(open, exit);
  const pickOne = selected !== undefined;

  const close = useCallback((returnFocus: boolean) => {
    if (returnFocus) triggerRef.current?.focus();
    setOpen(false);
  }, []);

  function openMenu(): void {
    setAsSheet(isPhoneViewport());
    setPosition(null);
    setOpen(true);
  }

  const place = useCallback(() => {
    const trigger = triggerRef.current;
    // The popover, not the list inside it: its padding counts towards the edge clearance.
    const popover = layerRef.current;
    if (!trigger || !popover) return;
    const anchor = trigger.getBoundingClientRect();
    const width = popover.offsetWidth;
    const centre = anchor.left + anchor.width / 2;
    const left = Math.max(EDGE, Math.min(window.innerWidth - width - EDGE, centre - width / 2));
    const originX = `${Math.round(centre - left)}px`;
    setPosition(
      placement === 'above'
        ? { left, bottom: window.innerHeight - anchor.top + GAP, origin: `${originX} 100%` }
        : { left, top: anchor.bottom + GAP, origin: `${originX} 0%` },
    );
  }, [placement, layerRef]);

  useLayoutEffect(() => {
    if (!open || asSheet) return undefined;
    place();
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    return () => {
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', place, true);
    };
  }, [open, asSheet, place]);

  // A popover cannot take focus while it is still hidden, so focus waits for its position.
  const placed = asSheet || position !== null;

  // Focus goes in on open: to the chosen item of a pick-one menu, else the first.
  useEffect(() => {
    if (!open || !placed) return;
    const menu = menuRef.current;
    const target =
      menu?.querySelector<HTMLElement>('[aria-checked="true"]') ??
      menu?.querySelector<HTMLElement>('[role^="menuitem"]:not([aria-disabled="true"])');
    target?.focus();
  }, [open, placed]);

  useEffect(() => {
    if (!open) return undefined;
    function handlePointerDown(event: MouseEvent): void {
      const target = event.target as Node;
      // The sheet's scrim is inside the layer; its own click closes the sheet.
      if (layerRef.current?.contains(target) || triggerRef.current?.contains(target)) return;
      setOpen(false);
    }
    document.addEventListener('mousedown', handlePointerDown);
    return () => document.removeEventListener('mousedown', handlePointerDown);
  }, [open, layerRef]);

  function handleMenuKeyDown(event: React.KeyboardEvent): void {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      close(true);
      return;
    }
    if (event.key === 'Tab') {
      // Focus the trigger before the menu goes, so the browser's Tab moves on from it.
      close(true);
      return;
    }
    const enabled = Array.from(
      menuRef.current?.querySelectorAll<HTMLElement>('[role^="menuitem"]:not([aria-disabled="true"])') ?? [],
    );
    if (enabled.length === 0) return;
    const current = enabled.indexOf(document.activeElement as HTMLElement);
    let next: number;
    // With no item focused (a click landed on the menu itself), Down goes to the first and Up to the last.
    if (event.key === 'ArrowDown') next = (current + 1) % enabled.length;
    else if (event.key === 'ArrowUp') next = current === -1 ? enabled.length - 1 : (current - 1 + enabled.length) % enabled.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = enabled.length - 1;
    else return;
    event.preventDefault();
    enabled[next]?.focus();
  }

  function pick(item: MenuItem): void {
    if (item.disabled === true) return;
    close(true);
    onSelect(item.id);
  }

  const triggerProps: MenuTriggerProps = {
    ref: triggerRef,
    'aria-haspopup': 'menu',
    'aria-expanded': open,
    'aria-controls': open ? menuId : undefined,
    onClick: () => (open ? close(false) : openMenu()),
    onKeyDown: (event) => {
      if (!open && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
        event.preventDefault();
        openMenu();
      }
    },
  };

  const list = (
    <div
      ref={menuRef}
      id={menuId}
      role="menu"
      aria-label={label}
      tabIndex={-1}
      className={styles['list']}
      onKeyDown={handleMenuKeyDown}
    >
      {header !== undefined && <div className={styles['header']}>{header}</div>}
      {title !== undefined && (
        <div className={styles['title']} aria-hidden="true">
          {title}
        </div>
      )}
      {items.map((item) => {
        const checked = pickOne && item.id === selected;
        return (
          <button
            key={item.id}
            type="button"
            role={pickOne ? 'menuitemradio' : 'menuitem'}
            aria-checked={pickOne ? checked : undefined}
            aria-disabled={item.disabled === true ? true : undefined}
            tabIndex={-1}
            className={cn(styles['item'], pickOne && styles['item-pick'])}
            onClick={() => pick(item)}
          >
            {pickOne && <Icon name="check" size="small" className={cn(styles['check'], checked && styles['check-on'])} />}
            <span className={styles['label']}>{item.label}</span>{' '}
            {item.count !== undefined && <span className={styles['count']}>{item.count}</span>}
          </button>
        );
      })}
    </div>
  );

  const layer = asSheet ? (
    <div ref={layerRef} className={styles['sheet-layer']} inert={leaving}>
      <div data-scrim="" className={cn(styles['scrim'], motion['fade-in'])} aria-hidden="true" onClick={() => close(true)} />
      <div data-sheet="" className={cn(styles['sheet'], glass['glass'], glass['solid'], className)}>
        <span className={styles['grabber']} aria-hidden="true" />
        {list}
      </div>
    </div>
  ) : (
    <div
      ref={layerRef}
      className={cn(styles['popover'], glass['glass'], glass['solid'], position !== null && motion['pop-in'], className)}
      style={
        position === null
          ? { visibility: 'hidden' }
          : { left: position.left, top: position.top, bottom: position.bottom, transformOrigin: position.origin }
      }
      inert={leaving}
    >
      {list}
    </div>
  );

  return (
    <>
      {renderTrigger(triggerProps)}
      {present && createPortal(layer, document.body)}
    </>
  );
}
