import React, { useEffect, useRef, useState } from 'react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { useAuth } from '../../../hooks/useAuth';
import { cn } from '../../../lib/cn';
import { SETTINGS_PLACES, SETTINGS_ROOT } from '../settingsNav';
import styles from './SettingsFrame.module.css';

/** Which edges of a scrolling box have more beyond them. */
export function overflowEdges(top: number, height: number, full: number): { start: boolean; end: boolean } {
  return { start: top > 1, end: full - height - top > 1 };
}

/**
 * The frame every page under Settings sits in. Wide, a sidebar lists the places beside the page,
 * as in a desktop's own settings; on a phone the list is the Settings page itself, and each page
 * it opens leads back to it. Anyone but an admin gets the page alone.
 */
export function SettingsFrame({ children }: { children: React.ReactNode }): React.ReactElement {
  const { role } = useAuth();
  const { pathname } = useLocation();
  const admin = role === 'admin';
  const list = useRef<HTMLElement>(null);
  const [edges, setEdges] = useState({ start: false, end: false });
  useEffect(() => {
    const el = list.current;
    if (!el) return undefined;
    const update = (): void => {
      const next = overflowEdges(el.scrollTop, el.clientHeight, el.scrollHeight);
      setEdges((prev) => (prev.start === next.start && prev.end === next.end ? prev : next));
    };
    update();
    el.addEventListener('scroll', update, { passive: true });
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(update) : null;
    observer?.observe(el);
    return () => {
      el.removeEventListener('scroll', update);
      observer?.disconnect();
    };
  }, [admin]);
  // One shape whoever is signed in, so the page keeps its state when the role arrives.
  return (
    <div className={cn(admin && styles['frame'])}>
      {admin && (
        <nav
          ref={list}
          aria-label="Settings sections"
          className={styles['sidebar']}
          data-fade-start={edges.start}
          data-fade-end={edges.end}
        >
          {SETTINGS_PLACES.map((group) => (
            <div key={group.title ?? 'top'} className={styles['group']}>
              {group.title !== null && <p className={styles['caption']}>{group.title}</p>}
              {group.places.map((place) => (
                <NavLink
                  key={place.to}
                  to={place.to}
                  end
                  className={({ isActive }) => cn(styles['link'], isActive && styles['on'])}
                >
                  {place.label}
                </NavLink>
              ))}
            </div>
          ))}
        </nav>
      )}
      <div className={cn(admin && styles['content'])}>
        {admin && pathname !== SETTINGS_ROOT && (
          <div className={styles['bar']}>
            <Link to={SETTINGS_ROOT} className={styles['back']}>
              <Icon name="chevron-left" size="medium" />
              Settings
            </Link>
          </div>
        )}
        {children}
      </div>
    </div>
  );
}
