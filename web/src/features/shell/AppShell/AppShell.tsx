import React from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useLogout, useMe, useSetupStatus } from '../../../api/hooks';
import type { User } from '../../../api/types';
import { cn } from '../../../lib/cn';
import { deriveInitials } from '../../../lib/deriveInitials';
import { Background } from '../../../components/layout/Background/Background';
import { Brand } from '../../../components/primitives/Brand/Brand';
import { UserMenu } from '../../../components/patterns/UserMenu/UserMenu';
import { IndexNotice } from '../IndexNotice/IndexNotice';
import { NavPill } from '../NavPill/NavPill';
import { glowFor, isDocumentPath } from '../screens';
import { useNavAway } from './useNavAway';
import styles from './AppShell.module.css';

const ENTRY_PATHS = new Set(['/login', '/setup']);

function Chrome({ user, onDocument }: { user: User; onDocument: boolean }): React.ReactElement {
  const logout = useLogout();
  const navigate = useNavigate();
  const away = useNavAway(onDocument);

  async function signOut(): Promise<void> {
    try {
      await logout.mutateAsync();
    } catch {
      // A failed sign-out still clears the cached user, and the gate re-resolves at /login.
    }
    navigate('/login', { replace: true });
  }

  return (
    <div className={cn(styles['chrome'], onDocument && styles['on-document'], away && styles['away'])}>
      <div className={styles['fade-top']} aria-hidden="true" />
      <div className={styles['fade-bottom']} aria-hidden="true" />
      <header className={styles['top']}>
        <Link to="/" className={styles['brand']}>
          <Brand />
        </Link>
        <div className={styles['end']}>
          <IndexNotice />
          <UserMenu
            initials={deriveInitials(user.display_name, user.username)}
            displayName={user.display_name}
            username={user.username}
            email={user.email}
            onSignOut={() => void signOut()}
            className={styles['account']}
          />
        </div>
      </header>
      <NavPill isAdmin={user.role === 'admin'} dense={onDocument} className={styles['nav']} />
    </div>
  );
}

/**
 * The frame every screen sits in: the living background, and for a signed-in
 * person the wordmark, the nav pill, the index's state and the account menu.
 * Sign-in and setup get the background alone.
 */
export function AppShell({ children }: { children: React.ReactNode }): React.ReactElement {
  const { pathname, search } = useLocation();
  const entry = ENTRY_PATHS.has(pathname);
  const setupDone = useSetupStatus().data?.needed === false;
  const user = useMe({ enabled: setupDone && !entry }).data?.user;

  return (
    <>
      <Background glow={glowFor(pathname, search)} />
      {/* First, so the nav and the account menu come first in Tab order; all of it is position: fixed. */}
      {user !== undefined && !entry && <Chrome user={user} onDocument={isDocumentPath(pathname)} />}
      {children}
    </>
  );
}
