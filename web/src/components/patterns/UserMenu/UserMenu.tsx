import React from 'react';
import { cn } from '../../../lib/cn';
import glass from '../../../styles/glass.module.css';
import { Menu, type MenuItem } from '../Menu/Menu';
import styles from './UserMenu.module.css';

export interface UserMenuAction {
  id: string;
  label: string;
  onSelect: () => void;
}

export interface UserMenuProps {
  /** 1–2 character initials shown on the trigger. */
  initials: string;
  /** The user's display name. When `null`, `username` is shown instead. */
  displayName: string | null;
  /** The fallback header label when `displayName` is `null`; supply it whenever that can happen. */
  username?: string;
  /** The user's email, shown under the name. May be `null` (then omitted). */
  email: string | null;
  /** Called on "Sign out"; the caller performs the logout and routing. */
  onSignOut: () => void;
  /** Items above "Sign out", such as the user's own account. */
  actions?: ReadonlyArray<UserMenuAction>;
  className?: string | undefined;
}

const SIGN_OUT = 'sign-out';

/**
 * The account menu: a round glass initials button opening a `Menu` with who is
 * signed in at its head, any `actions`, and "Sign out". A sheet on a phone.
 */
export function UserMenu({
  initials,
  displayName,
  username,
  email,
  onSignOut,
  actions = [],
  className,
}: UserMenuProps): React.ReactElement {
  const headerName = displayName ?? username ?? 'Account';
  const items: MenuItem[] = [...actions.map(({ id, label }) => ({ id, label })), { id: SIGN_OUT, label: 'Sign out' }];

  function handleSelect(id: string): void {
    if (id === SIGN_OUT) onSignOut();
    else actions.find((action) => action.id === id)?.onSelect();
  }

  return (
    <Menu
      label="Account"
      header={
        <div className={styles['who']}>
          <span className={styles['name']}>{headerName}</span>
          {email !== null && email !== '' && <span className={styles['email']}>{email}</span>}
        </div>
      }
      items={items}
      onSelect={handleSelect}
      renderTrigger={(triggerProps) => (
        <button
          type="button"
          {...triggerProps}
          className={cn(styles['trigger'], glass['glass'], glass['regular'], className)}
          aria-label={`${initials} account menu`}
        >
          {initials}
        </button>
      )}
    />
  );
}
