import React from 'react';
import { SettingsFrame } from '../../shell/SettingsFrame/SettingsFrame';
import { PageHeader } from '../../../components/primitives/PageHeader/PageHeader';
import { Button } from '../../../components/primitives/Button/Button';
import { EmptyState } from '../../../components/patterns/EmptyState/EmptyState';
import { ErrorState } from '../../../components/patterns/ErrorState/ErrorState';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import { Toast } from '../../../components/patterns/Toast/Toast';
import { errorDetail } from '../../../api/client';
import { useApiKeys, useDeleteApiKey } from '../../../api/hooks';
import { useAuth } from '../../../hooks/useAuth';
import type { ApiKey } from '../../../api/types';
import { cn } from '../../../lib/cn';
import { formatShortDate } from '../../../lib/formatDate';
import { relativeTime } from '../../../lib/relativeTime';
import { keyStateOf, scopeLabel } from '../apiKeyFormData';
import type { KeyWithUsage } from '../../../api/account';
import { useArmedConfirm } from '../useArmedConfirm';
import { CreateKeySheet } from '../APIKeySheets/CreateKeySheet';
import { EditKeySheet } from '../APIKeySheets/EditKeySheet';
import access from '../access.module.css';
import styles from './APIKeysScreen.module.css';

/** Said after the use count, so it starts in lower case. */
function expiryText(key: ApiKey): string {
  if (key.revoked_at !== null) return `revoked ${formatShortDate(key.revoked_at)}`;
  if (key.expires_at === null) return 'never expires';
  const date = formatShortDate(key.expires_at);
  return keyStateOf(key) === 'expired' ? `expired ${date}` : `expires ${date}`;
}

function usageText(key: ApiKey): string {
  const requests = `${key.request_count.toLocaleString()} ${key.request_count === 1 ? 'request' : 'requests'}`;
  const last = key.last_used_at === null ? 'never used' : `last used ${relativeTime(key.last_used_at)}`;
  return `${requests} · ${last} · ${expiryText(key)}`;
}

/** Today's tokens against the daily limit: a line, and a thin bar when there is a limit. */
function Quota({ apiKey }: { apiKey: KeyWithUsage }): React.ReactElement | null {
  const used = apiKey.tokens_used_today;
  const limit = apiKey.daily_token_quota ?? 0;
  if (used === undefined || (limit === 0 && used === 0)) return null;
  if (limit === 0) {
    return <span className={styles['line']}>{used.toLocaleString()} tokens today, no daily limit</span>;
  }
  const share = Math.min(1, used / limit);
  const full = used >= limit;
  return (
    <>
      <span className={styles['line']}>
        {used.toLocaleString()} of {limit.toLocaleString()} tokens today{full ? ' · limit reached' : ''}
      </span>
      <span
        className={styles['meter']}
        role="meter"
        aria-label={`Tokens used today by ${apiKey.name}`}
        aria-valuemin={0}
        aria-valuemax={limit}
        aria-valuenow={Math.min(used, limit)}
      >
        <span
          className={cn(styles['meter-fill'], full && styles['meter-full'])}
          style={{ width: `${Math.round(share * 100)}%` }}
        />
      </span>
    </>
  );
}

/**
 * Every key anyone made, with what it may do and how much it is used. Making a
 * key shows the secret once; an admin can revoke any key but only edit their own.
 */
export function APIKeysScreen(): React.ReactElement {
  const keysQuery = useApiKeys();
  const deleteKey = useDeleteApiKey();
  const { user: me } = useAuth();
  const [creating, setCreating] = React.useState(false);
  const [editing, setEditing] = React.useState<ApiKey | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const confirm = useArmedConfirm<number>();

  const keys: KeyWithUsage[] = keysQuery.data?.keys ?? [];
  const failed = keysQuery.isError && keysQuery.data === undefined;

  async function remove(key: ApiKey): Promise<void> {
    setError(null);
    try {
      await deleteKey.mutateAsync(key.id);
    } catch (caught) {
      setError(errorDetail(caught, 'Could not revoke the key. Try again.'));
    } finally {
      confirm.disarm();
    }
  }

  return (
    <SettingsFrame>
      <div className={access['column']}>
        <PageHeader
          title="API keys"
          description="Let a script or an assistant use your documents without signing in."
          className={access['lede-gap']}
          actions={
            <Button icon="plus" onClick={() => setCreating(true)}>
              New key
            </Button>
          }
        />

        {keysQuery.isLoading ? (
          <LoadingState label="Loading API keys" />
        ) : failed ? (
          <ErrorState
            message="Could not load API keys."
            onRetry={() => void keysQuery.refetch()}
            retrying={keysQuery.isFetching}
          />
        ) : keys.length === 0 ? (
          <EmptyState
            message="No API keys yet"
            description="Make one to connect a script or an assistant. You will see the key once, when you make it."
          />
        ) : (
          <>
            <div className={access['group']}>
              <ul className={styles['list']}>
                {keys.map((key) => {
                  const state = keyStateOf(key);
                  const isActive = state === 'active';
                  const armed = confirm.armed === key.id;
                  const action = isActive ? 'revoke' : 'delete';
                  return (
                    <li key={key.id} className={cn(styles['item'], !isActive && styles['muted'])}>
                      <div className={styles['main']}>
                        <span className={styles['name']}>
                          {key.name}
                          {state === 'expired' && <span className={styles['aside']}> · expired</span>}
                          {state === 'revoked' && <span className={styles['aside']}> · revoked</span>}
                        </span>
                        <span className={styles['line']}>
                          <span className={styles['prefix']}>{key.key_prefix}…</span> ·{' '}
                          {key.scopes.map(scopeLabel).join(', ')}
                          {key.owner_id !== me?.id && ` · ${key.owner_name}`}
                        </span>
                        <span className={styles['line']}>{usageText(key)}</span>
                        {isActive && <Quota apiKey={key} />}
                      </div>
                      <div className={styles['actions']} {...confirm.armedProps} aria-busy={armed && deleteKey.isPending ? true : undefined}>
                        {isActive && key.owner_id === me?.id && (
                          <Button variant="ghost" size="small" aria-label={`Edit ${key.name}`} onClick={() => setEditing(key)}>
                            Edit
                          </Button>
                        )}
                        {armed ? (
                          <Button
                            variant="destructive"
                            size="small"
                            aria-label={`Confirm ${action} ${key.name}`}
                            onClick={() => {
                              // Not disabled while deleting: a disabled button would drop keyboard focus.
                              if (confirm.canConfirm() && !deleteKey.isPending) void remove(key);
                            }}
                          >
                            {deleteKey.isPending ? 'Working…' : 'Confirm'}
                          </Button>
                        ) : (
                          <Button
                            variant="destructive"
                            size="small"
                            aria-label={`${isActive ? 'Revoke' : 'Delete'} ${key.name}`}
                            onClick={() => confirm.arm(key.id)}
                          >
                            {isActive ? 'Revoke' : 'Delete'}
                          </Button>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            </div>
            <p className={access['note']}>
              Send a key as <code>Authorization: Bearer &lt;key&gt;</code>. Only the first characters are kept, so a lost key
              cannot be shown again: revoke it and make a new one.
            </p>
          </>
        )}

        <CreateKeySheet isOpen={creating} onClose={() => setCreating(false)} />
        <EditKeySheet apiKey={editing} onClose={() => setEditing(null)} />

        {error !== null && <Toast message={error} variant="error" onDismiss={() => setError(null)} />}
      </div>
    </SettingsFrame>
  );
}
