import React from 'react';
import { SettingsFrame } from '../../shell/SettingsFrame/SettingsFrame';
import { PageHeader } from '../../../components/primitives/PageHeader/PageHeader';
import { Input } from '../../../components/primitives/Input/Input';
import { Button } from '../../../components/primitives/Button/Button';
import { ErrorState } from '../../../components/patterns/ErrorState/ErrorState';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import { ApiError, errorDetail } from '../../../api/client';
import { useMe, useSetupStatus } from '../../../api/hooks';
import { cn } from '../../../lib/cn';
import { validatePassword } from '../../../lib/credentials';
import type { User } from '../../../api/types';
import { useChangeOwnPassword, useUpdateOwnAccount } from '../../../api/account';
import { EMAIL_MESSAGE, EMAIL_SHAPE } from '../email';
import { ROLE_LABELS } from '../userLabels';
import access from '../access.module.css';
import styles from './AccountScreen.module.css';

/** How long "Saved." stays up. */
const STATUS_MS = 4000;

function ProfileSection({ user }: { user: User }): React.ReactElement {
  const update = useUpdateOwnAccount();
  const [displayName, setDisplayName] = React.useState(user.display_name ?? '');
  // Under single sign-on the email is what signs them in, so the server refuses a change.
  const emailLocked = useSetupStatus().data?.sso.enabled === true;
  const [email, setEmail] = React.useState(user.email ?? '');
  const [emailError, setEmailError] = React.useState<string | undefined>();
  const [problem, setProblem] = React.useState<string | null>(null);
  const [saved, setSaved] = React.useState(false);

  const name = displayName.trim();
  const mail = email.trim();
  const dirty = name !== (user.display_name ?? '') || mail !== (user.email ?? '');

  React.useEffect(() => {
    if (!saved) return undefined;
    const timer = setTimeout(() => setSaved(false), STATUS_MS);
    return () => clearTimeout(timer);
  }, [saved]);

  async function handleSubmit(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    if (update.isPending || !dirty) return;
    setProblem(null);
    setSaved(false);
    if (mail !== '' && !EMAIL_SHAPE.test(mail)) {
      setEmailError(EMAIL_MESSAGE);
      return;
    }
    try {
      const result = await update.mutateAsync({
        // Only what changed; an empty email is how the server is told to remove it.
        ...(name !== (user.display_name ?? '') ? { display_name: name } : {}),
        ...(mail !== (user.email ?? '') ? { email: mail } : {}),
      });
      setDisplayName(result.user.display_name ?? '');
      setEmail(result.user.email ?? '');
      setSaved(true);
    } catch (error) {
      setProblem(errorDetail(error, 'Could not save your details. Try again.'));
    }
  }

  return (
    <section className={styles['section']} aria-labelledby="account-profile">
      <h2 id="account-profile" className={styles['heading']}>
        Your details
      </h2>
      <form className={cn(access['group'], styles['card'])} onSubmit={(event) => void handleSubmit(event)} noValidate>
        <div className={access['fields']}>
          <Input
            id="account-name"
            label="Name"
            hint="Shown instead of your username."
            value={displayName}
            autoComplete="name"
            onChange={(e) => {
              setDisplayName(e.target.value);
              setSaved(false);
            }}
          />
          {!emailLocked && <Input
            id="account-email"
            label="Email"
            type="email"
            hint="Leave empty to remove it."
            value={email}
            error={emailError}
            autoComplete="email"
            spellCheck={false}
            onChange={(e) => {
              setEmail(e.target.value);
              setEmailError(undefined);
              setSaved(false);
            }}
          />}
        </div>
        <div className={styles['after']}>
          <Button type="submit" disabled={!dirty} aria-busy={update.isPending || undefined}>
            {update.isPending ? 'Saving…' : 'Save'}
          </Button>
          {saved && (
            <span className={styles['status']} role="status">
              Saved.
            </span>
          )}
          {problem !== null && (
            <span className={styles['problem']} role="alert">
              {problem}
            </span>
          )}
        </div>
      </form>
    </section>
  );
}

interface PasswordErrors {
  current?: string | undefined;
  next?: string | undefined;
  confirm?: string | undefined;
}

function PasswordSection(): React.ReactElement {
  const change = useChangeOwnPassword();
  const [current, setCurrent] = React.useState('');
  const [next, setNext] = React.useState('');
  const [confirm, setConfirm] = React.useState('');
  const [errors, setErrors] = React.useState<PasswordErrors>({});
  const [problem, setProblem] = React.useState<string | null>(null);
  const [done, setDone] = React.useState(false);

  const filled = current !== '' && next !== '' && confirm !== '';

  function clear(key: keyof PasswordErrors): void {
    setErrors((prev) => ({ ...prev, [key]: undefined }));
    setDone(false);
  }

  async function handleSubmit(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    if (change.isPending) return;
    setProblem(null);
    setDone(false);
    const found: PasswordErrors = {};
    if (current === '') found.current = 'Enter your current password.';
    const nextError = validatePassword(next);
    if (nextError !== undefined) found.next = nextError;
    else if (next !== confirm) found.confirm = 'The two passwords do not match.';
    setErrors(found);
    if (Object.keys(found).length > 0) return;
    try {
      await change.mutateAsync({ current_password: current, new_password: next });
      setCurrent('');
      setNext('');
      setConfirm('');
      setDone(true);
    } catch (error) {
      if (error instanceof ApiError && error.status === 400) {
        setErrors({ current: 'That is not your current password.' });
      } else if (error instanceof ApiError && error.status === 429) {
        setProblem('Too many wrong attempts. Wait a few minutes, then try again.');
      } else {
        setProblem(errorDetail(error, 'Could not change your password. Try again.'));
      }
    }
  }

  return (
    <section className={styles['section']} aria-labelledby="account-password">
      <h2 id="account-password" className={styles['heading']}>
        Password
      </h2>
      <form className={cn(access['group'], styles['card'])} onSubmit={(event) => void handleSubmit(event)} noValidate>
        <div className={access['fields']}>
          <Input
            id="account-current-password"
            label="Current password"
            type="password"
            value={current}
            error={errors.current}
            autoComplete="current-password"
            onChange={(e) => {
              setCurrent(e.target.value);
              clear('current');
            }}
          />
          <Input
            id="account-new-password"
            label="New password"
            type="password"
            hint="At least 12 characters."
            value={next}
            error={errors.next}
            autoComplete="new-password"
            onChange={(e) => {
              setNext(e.target.value);
              clear('next');
            }}
          />
          <Input
            id="account-confirm-password"
            label="Confirm new password"
            type="password"
            value={confirm}
            error={errors.confirm}
            autoComplete="new-password"
            onChange={(e) => {
              setConfirm(e.target.value);
              clear('confirm');
            }}
          />
        </div>
        <div className={styles['after']}>
          <Button type="submit" disabled={!filled} aria-busy={change.isPending || undefined}>
            {change.isPending ? 'Changing…' : 'Change password'}
          </Button>
          {done && (
            <span className={styles['status']} role="status">
              Password changed. Your other devices were signed out.
            </span>
          )}
          {problem !== null && (
            <span className={styles['problem']} role="alert">
              {problem}
            </span>
          )}
        </div>
      </form>
    </section>
  );
}

/** The signed-in person's own details and password, open to every role; an admin finds it among the Settings places. */
export function AccountScreen(): React.ReactElement {
  const me = useMe();
  const user = me.data?.user ?? null;

  return (
    <SettingsFrame>
      <div className={access['column']}>
        <PageHeader
          title="Your account"
          description={user === null ? undefined : `${user.username} · ${ROLE_LABELS[user.role]}`}
          className={access['lede-gap']}
        />
        {user !== null ? (
          <>
            <ProfileSection user={user} />
            <PasswordSection />
          </>
        ) : me.isLoading ? (
          <LoadingState label="Loading your account" />
        ) : (
          <ErrorState
            message="Could not load your account."
            onRetry={() => void me.refetch()}
            retrying={me.isFetching}
          />
        )}
      </div>
    </SettingsFrame>
  );
}
