import React from 'react';
import { Link as RouterLink } from 'react-router-dom';
import { SettingsFrame } from '../../shell/SettingsFrame/SettingsFrame';
import { PageHeader } from '../../../components/primitives/PageHeader/PageHeader';
import { Avatar } from '../../../components/primitives/Avatar/Avatar';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { Button } from '../../../components/primitives/Button/Button';
import { Skeleton } from '../../../components/primitives/Skeleton/Skeleton';
import { EmptyState } from '../../../components/patterns/EmptyState/EmptyState';
import { ErrorState } from '../../../components/patterns/ErrorState/ErrorState';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import { Toast } from '../../../components/patterns/Toast/Toast';
import { useApiKeys, useUsers } from '../../../api/hooks';
import { useAuth } from '../../../hooks/useAuth';
import type { User } from '../../../api/types';
import { cn } from '../../../lib/cn';
import { deriveInitials } from '../../../lib/deriveInitials';
import { relativeTime } from '../../../lib/relativeTime';
import { CreateUserSheet } from '../UserSheets/CreateUserSheet';
import { EditUserSheet } from '../UserSheets/EditUserSheet';
import { ROLE_LABELS, userLabel } from '../userLabels';
import access from '../access.module.css';
import styles from './UsersScreen.module.css';

function lastSignIn(user: User): string {
  if (user.last_login_at === null) return 'Never signed in';
  return relativeTime(user.last_login_at);
}

/** The people who can sign in: a list to open, and a sheet to add or change one. */
export function UsersScreen(): React.ReactElement {
  const usersQuery = useUsers();
  const keysQuery = useApiKeys();
  const { user: me } = useAuth();
  // The sheet for one person, or the add sheet.
  const [editing, setEditing] = React.useState<User | null>(null);
  const [adding, setAdding] = React.useState(false);
  const [notice, setNotice] = React.useState<string | null>(null);
  // The person just added, so their row eases in once.
  const [arrivedId, setArrivedId] = React.useState<number | null>(null);

  const users = usersQuery.data?.users ?? [];
  const failed = usersQuery.isError && usersQuery.data === undefined;
  // Looked up from the list, so a save that changes the row shows in the open sheet.
  const editingUser = editing === null ? null : (users.find((u) => u.id === editing.id) ?? editing);

  function activeKeyCount(user: User): number | undefined {
    if (keysQuery.data === undefined) return undefined;
    const now = Date.now();
    return keysQuery.data.keys.filter(
      (k) =>
        k.owner_id === user.id &&
        k.revoked_at === null &&
        (k.expires_at === null || new Date(k.expires_at).getTime() >= now),
    ).length;
  }

  return (
    <SettingsFrame>
      <div className={access['column']}>
        <PageHeader
          title="Users"
          description="People who can sign in. You set their password when you add them."
          className={access['lede-gap']}
          actions={
            <Button icon="plus" onClick={() => setAdding(true)}>
              Add user
            </Button>
          }
        />

        {usersQuery.isLoading ? (
          <>
            <LoadingState label="Loading users" />
            <div className={access['group']} aria-hidden="true">
              {[0, 1, 2].map((n) => (
                <div key={n} className={styles['skeleton-row']}>
                  <Skeleton variant="circular" />
                  <Skeleton variant="text" lines={2} width="half" />
                </div>
              ))}
            </div>
          </>
        ) : failed ? (
          <ErrorState
            message="Could not load users."
            onRetry={() => void usersQuery.refetch()}
            retrying={usersQuery.isFetching}
          />
        ) : users.length === 0 ? (
          <EmptyState
            message="No users yet"
            description="Add the first person who should be able to sign in."
            action={<Button onClick={() => setAdding(true)}>Add user</Button>}
          />
        ) : (
          <div className={access['group']}>
            <ul className={styles['list']}>
              {users.map((user) => {
                const isMe = me?.id === user.id;
                const suspended = user.status === 'suspended';
                const content = (
                  <>
                    <Avatar initials={deriveInitials(user.display_name, user.username)} />
                    <span className={styles['who']}>
                      <span className={styles['name']}>
                        {userLabel(user)}
                        {isMe && <span className={styles['aside']}> (you)</span>}
                        {suspended && <span className={styles['aside']}> · suspended</span>}
                      </span>
                      <span className={styles['email']}>{user.email ?? user.username}</span>
                    </span>
                    <span className={styles['role']}>{ROLE_LABELS[user.role]}</span>
                    <span className={styles['last']}>{lastSignIn(user)}</span>
                    <Icon name="chevron-right" size="small" className={styles['chevron']} />
                  </>
                );
                return (
                  <li
                    key={user.id}
                    className={cn(styles['item'], suspended && styles['muted'], arrivedId === user.id && styles['arrive'])}
                  >
                    {isMe ? (
                      // Your own account is changed on the account page, where the current password is asked for.
                      <RouterLink to="/settings/account" className={styles['row']}>
                        {content}
                      </RouterLink>
                    ) : (
                      <button
                        type="button"
                        className={styles['row']}
                        // The visible text first, so a spoken name matches it, then what the row does.
                        aria-label={[
                          suspended ? `${userLabel(user)} · suspended` : userLabel(user),
                          user.email ?? user.username,
                          ROLE_LABELS[user.role],
                          lastSignIn(user),
                          'edit',
                        ].join(', ')}
                        onClick={() => setEditing(user)}
                      >
                        {content}
                      </button>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        <CreateUserSheet
          isOpen={adding}
          onClose={() => setAdding(false)}
          onCreated={(created) => {
            setAdding(false);
            setArrivedId(created.id);
            setNotice(`Added ${userLabel(created)}.`);
          }}
        />
        <EditUserSheet
          user={editingUser}
          activeKeyCount={editingUser === null ? undefined : activeKeyCount(editingUser)}
          onClose={() => setEditing(null)}
          onDone={(message) => {
            setEditing(null);
            setNotice(message);
          }}
        />

        {notice !== null && (
          <Toast message={notice} variant="info" dismissAfterMs={4000} onDismiss={() => setNotice(null)} />
        )}
      </div>
    </SettingsFrame>
  );
}
