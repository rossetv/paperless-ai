import React from 'react';
import { Input } from '../../../components/primitives/Input/Input';
import { Button } from '../../../components/primitives/Button/Button';
import { ApiError } from '../../../api/client';
import type { User } from '../../../api/types';
import { validateUsername, validatePassword } from '../../../lib/credentials';
import { PasswordInput } from '../PasswordInput/PasswordInput';
import { useCreateAdmin, type CreateAdminRequest } from '../../../api/setup';
import entry from '../entry.module.css';

export interface AccountStepProps {
  token: string;
  onCreated: (user: User) => void;
  /** The server no longer takes the token (it restarted, say): it is asked for again. */
  onTokenRejected: () => void;
  /** Someone finished setup meanwhile. */
  onAlreadySetUp: () => void;
  onBack: () => void;
}

type Field = 'username' | 'name' | 'email' | 'password' | 'confirm';
type Errors = Partial<Record<Field, string | undefined>>;

/** The field a 422 belongs to; its message is all the client gets. */
function fieldOf(detail: string): Field | undefined {
  if (/\busername\b/i.test(detail)) return 'username';
  if (/\bpassword\b/i.test(detail)) return 'password';
  if (/\bemail\b/i.test(detail)) return 'email';
  if (/\bdisplay[ _]name\b/i.test(detail)) return 'name';
  return undefined;
}

/** The second step: the first admin, who is signed in as soon as the account exists. */
export function AccountStep({
  token,
  onCreated,
  onTokenRejected,
  onAlreadySetUp,
  onBack,
}: AccountStepProps): React.ReactElement {
  const [values, setValues] = React.useState<Record<Field, string>>({
    username: '',
    name: '',
    email: '',
    password: '',
    confirm: '',
  });
  const [errors, setErrors] = React.useState<Errors>({});
  const [alert, setAlert] = React.useState<string | null>(null);
  const createAdmin = useCreateAdmin();
  // Stays set once made: the wizard is still reading the checklist before it moves on.
  const creating = createAdmin.isPending || createAdmin.isSuccess;
  // The field to focus once the form is enabled again after a refusal.
  const [focusTarget, setFocusTarget] = React.useState<{ field: Field } | null>(null);

  React.useEffect(() => {
    if (focusTarget !== null) document.getElementById(`setup-${focusTarget.field}`)?.focus();
  }, [focusTarget]);

  function set(field: Field): (event: React.ChangeEvent<HTMLInputElement>) => void {
    return (event) => setValues((current) => ({ ...current, [field]: event.target.value }));
  }

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    const found: Errors = {
      username: validateUsername(values.username),
      password: validatePassword(values.password),
      confirm: values.password !== values.confirm ? 'The passwords do not match.' : undefined,
    };
    setErrors(found);
    setAlert(null);
    const first = (Object.keys(found) as Field[]).find((field) => found[field] !== undefined);
    if (first !== undefined) {
      setFocusTarget({ field: first });
      return;
    }

    const body: CreateAdminRequest = { token, username: values.username, password: values.password };
    const name = values.name.trim();
    const email = values.email.trim();
    if (name !== '') body.display_name = name;
    if (email !== '') body.email = email;

    try {
      onCreated(await createAdmin.mutateAsync(body));
    } catch (e) {
      if (e instanceof ApiError && e.status === 403) {
        onTokenRejected();
        return;
      }
      if (e instanceof ApiError && e.status === 409) {
        setAlert('Paperless AI is already set up. Sign in instead.');
        onAlreadySetUp();
        return;
      }
      const detail = e instanceof ApiError && e.status === 422 ? e.detail : undefined;
      const field = detail === undefined ? undefined : fieldOf(detail);
      if (detail !== undefined && field !== undefined) {
        setErrors({ [field]: detail });
        setFocusTarget({ field });
      } else {
        setAlert(detail ?? 'The account could not be created. Try again.');
        setFocusTarget({ field: 'username' });
      }
    }
  }

  return (
    <>
      <h1 className={entry['title']} tabIndex={-1}>
        Create your admin account
      </h1>
      <p className={entry['lede']}>You sign in with this. You can add other people later, in Admin.</p>
      <form onSubmit={(e) => void handleSubmit(e)} noValidate className={entry['form']}>
        <div className={entry['group']}>
          <Input
            id="setup-username"
            label="Username"
            name="username"
            value={values.username}
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            disabled={creating}
            hint="Letters, numbers, dots, underscores and hyphens."
            error={errors.username}
            onChange={set('username')}
          />
          <Input
            id="setup-name"
            label="Your name (optional)"
            name="name"
            value={values.name}
            autoComplete="name"
            disabled={creating}
            error={errors.name}
            onChange={set('name')}
          />
          <Input
            id="setup-email"
            label="Email (optional)"
            name="email"
            type="email"
            value={values.email}
            autoComplete="email"
            autoCapitalize="none"
            spellCheck={false}
            disabled={creating}
            error={errors.email}
            onChange={set('email')}
          />
        </div>
        <div className={entry['group']}>
          <PasswordInput
            id="setup-password"
            label="Password"
            name="password"
            value={values.password}
            autoComplete="new-password"
            disabled={creating}
            hint="At least 12 characters."
            error={errors.password}
            onChange={set('password')}
          />
          <PasswordInput
            id="setup-confirm"
            label="Confirm password"
            name="confirm"
            value={values.confirm}
            autoComplete="new-password"
            disabled={creating}
            error={errors.confirm}
            onChange={set('confirm')}
          />
        </div>

        {alert !== null && (
          <p className={entry['alert']} role="alert">
            {alert}
          </p>
        )}

        <div className={entry['actions']}>
          <Button variant="ghost" size="large" disabled={creating} onClick={onBack}>
            Back
          </Button>
          <Button type="submit" size="large" disabled={creating} className={entry['actions-end']}>
            {creating ? 'Creating…' : 'Create account'}
          </Button>
        </div>
      </form>
    </>
  );
}
