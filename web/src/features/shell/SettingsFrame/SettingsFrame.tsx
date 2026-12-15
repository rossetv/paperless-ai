import React from 'react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { useAuth } from '../../../hooks/useAuth';
import { cn } from '../../../lib/cn';
import { SETTINGS_PLACES, SETTINGS_ROOT } from '../settingsNav';
import styles from './SettingsFrame.module.css';

/**
 * The frame every page under Settings sits in. Wide, a sidebar lists the places beside the page,
 * as in a desktop's own settings; on a phone the list is the Settings page itself, and each page
 * it opens leads back to it. Anyone but an admin gets the page alone.
 */
export function SettingsFrame({ children }: { children: React.ReactNode }): React.ReactElement {
  const { role } = useAuth();
  const { pathname } = useLocation();
  const admin = role === 'admin';
  // One shape whoever is signed in, so the page keeps its state when the role arrives.
  return (
    <div className={cn(admin && styles['frame'])}>
      {admin && (
        <nav aria-label="Settings sections" className={styles['sidebar']}>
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
