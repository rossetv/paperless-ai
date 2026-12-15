import React from 'react';
import { Modal } from '../../../components/patterns/Modal/Modal';
import { Input } from '../../../components/primitives/Input/Input';
import { Button } from '../../../components/primitives/Button/Button';
import { errorDetail } from '../../../api/client';
import { useCreateUser } from '../../../api/hooks';
import type { User } from '../../../api/types';
import { validatePassword, validateUsername } from '../../../lib/credentials';
import { EMAIL_MESSAGE, EMAIL_SHAPE } from '../email';
import { RoleField } from './RoleField';
import type { Role } from './RoleField';
import access from '../access.module.css';

const FORM_ID = 'create-user-form';

interface Errors {
  username?: string | undefined;
  email?: string | undefined;
  password?: string | undefined;
  confirm?: string | undefined;
}

function CreateUserForm({
  onCreated,
  onBusyChange,
}: {
  onCreated: (user: User) => void;
  onBusyChange: (busy: boolean) => void;
}): React.ReactElement {
  const createUser = useCreateUser();
  const [username, setUsername] = React.useState('');
  const [displayName, setDisplayName] = React.useState('');
  const [email, setEmail] = React.useState('');
  const [role, setRole] = React.useState<Role>('member');
  const [password, setPassword] = React.useState('');
  const [confirm, setConfirm] = React.useState('');
  const [errors, setErrors] = React.useState<Errors>({});
  const [serverError, setServerError] = React.useState<string | null>(null);

  React.useEffect(() => onBusyChange(createUser.isPending), [createUser.isPending, onBusyChange]);

  function clear(key: keyof Errors): void {
    setErrors((prev) => ({ ...prev, [key]: undefined }));
  }

  async function handleSubmit(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    if (createUser.isPending) return;
    setServerError(null);
    const next: Errors = {};
    const usernameError = username.trim() === '' ? 'Enter a username.' : validateUsername(username.trim());
    if (usernameError !== undefined) next.username = usernameError;
    if (email.trim() !== '' && !EMAIL_SHAPE.test(email.trim())) next.email = EMAIL_MESSAGE;
    const passwordError = validatePassword(password);
    if (passwordError !== undefined) next.password = passwordError;
    else if (password !== confirm) next.confirm = 'The two passwords do not match.';
    setErrors(next);
    if (Object.keys(next).length > 0) return;
    try {
      const created = await createUser.mutateAsync({
        username: username.trim(),
        password,
        display_name: displayName.trim() === '' ? null : displayName.trim(),
        email: email.trim() === '' ? null : email.trim(),
        role,
      });
      onCreated(created.user);
    } catch (error) {
      setServerError(errorDetail(error, 'Could not add the user. Check the details and try again.'));
    }
  }

  return (
    <form id={FORM_ID} onSubmit={(event) => void handleSubmit(event)} noValidate autoComplete="off">
      <div className={access['fields']}>
        <Input
          id="new-user-username"
          label="Username"
          value={username}
          error={errors.username}
          autoCapitalize="none"
          spellCheck={false}
          onChange={(e) => {
            setUsername(e.target.value);
            clear('username');
          }}
        />
        <Input
          id="new-user-name"
          label="Name"
          hint="Optional. Shown instead of the username."
          value={displayName}
          onChange={(e) => setDisplayName(e.target.value)}
        />
        <Input
          id="new-user-email"
          label="Email"
          type="email"
          hint="Optional."
          value={email}
          error={errors.email}
          spellCheck={false}
          onChange={(e) => {
            setEmail(e.target.value);
            clear('email');
          }}
        />
        <RoleField value={role} onChange={setRole} />
        <Input
          id="new-user-password"
          label="Password"
          type="password"
          hint="At least 12 characters. Tell them yourself; they can change it on their account page."
          value={password}
          error={errors.password}
          autoComplete="new-password"
          onChange={(e) => {
            setPassword(e.target.value);
            clear('password');
          }}
        />
        <Input
          id="new-user-confirm"
          label="Confirm password"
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
      {serverError !== null && (
        <p className={access['error']} role="alert">
          {serverError}
        </p>
      )}
    </form>
  );
}

export interface CreateUserSheetProps {
  isOpen: boolean;
  onClose: () => void;
  onCreated: (user: User) => void;
}

/** Add a person: their sign-in name, how to show them, a role, and the password you give them. */
export function CreateUserSheet({ isOpen, onClose, onCreated }: CreateUserSheetProps): React.ReactElement {
  const [busy, setBusy] = React.useState(false);
  return (
    <Modal
      isOpen={isOpen}
      title="Add user"
      description="They sign in with the username and password you set here."
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form={FORM_ID} aria-busy={busy || undefined}>
            {busy ? 'Adding…' : 'Add user'}
          </Button>
        </>
      }
    >
      <CreateUserForm onCreated={onCreated} onBusyChange={setBusy} />
    </Modal>
  );
}
