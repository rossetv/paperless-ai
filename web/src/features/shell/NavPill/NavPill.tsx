import React, { useRef } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { cn } from '../../../lib/cn';
import { prefersReducedMotion } from '../../../lib/motion';
import glass from '../../../styles/glass.module.css';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { tabFor, tabLinks } from '../screens';
import { useLiquidHighlight } from './liquid';
import styles from './NavPill.module.css';

export interface NavPillProps {
  isAdmin: boolean;
  /** Over the cream paper the glass is deeper, so the labels keep their contrast. */
  dense?: boolean;
  className?: string | undefined;
}

/**
 * The floating nav: a glass pill of tabs whose highlight flows to the tab
 * chosen. Top centre on a desktop, along the bottom on a phone.
 */
export function NavPill({ isAdmin, dense = false, className }: NavPillProps): React.ReactElement {
  const { pathname, search } = useLocation();
  const active = tabFor(pathname, isAdmin, search);
  const nav = useRef<HTMLElement>(null);
  const blob = useRef<HTMLSpanElement>(null);
  useLiquidHighlight(nav, blob, active);

  return (
    <nav
      ref={nav}
      aria-label="Main"
      className={cn(styles['nav'], glass['glass'], dense ? glass['dense'] : glass['regular'], className)}
    >
      <span ref={blob} className={styles['blob']} aria-hidden="true" />
      {tabLinks(isAdmin).map((link) => {
        const current = link.tab === active;
        return (
          <Link
            key={link.tab}
            to={link.to}
            data-key={link.tab}
            aria-current={current ? 'page' : undefined}
            className={cn(styles['tab'], current && styles['on'])}
            onClick={(event) => {
              // The tab of the page already shown goes back to its top rather than reloading it.
              if (pathname === link.to && search === '') {
                event.preventDefault();
                window.scrollTo({ top: 0, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
              }
            }}
          >
            <Icon name={link.icon} className={styles['icon']} />
            <span>{link.label}</span>
          </Link>
        );
      })}
    </nav>
  );
}
