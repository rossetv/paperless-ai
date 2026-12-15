import React from 'react';
import { Modal } from '../../../components/patterns/Modal/Modal';
import { Input } from '../../../components/primitives/Input/Input';
import { Button } from '../../../components/primitives/Button/Button';
import { Checkbox } from '../../../components/primitives/Checkbox/Checkbox';
import { Disclosure } from '../../../components/primitives/Disclosure/Disclosure';
import { errorDetail } from '../../../api/client';
import { useDeleteUser, useUpdateUser } from '../../../api/hooks';
import type { UpdateUserRequest, User } from '../../../api/types';
import { validatePassword } from '../../../lib/credentials';
import { useArmedConfirm } from '../useArmedConfirm';
import { userLabel } from '../userLabels';
import { EMAIL_MESSAGE, EMAIL_SHAPE } from '../email';
import { RoleField } from './RoleField';
import type { Role } from './RoleField';
import access from '../access.module.css';
import styles from './UserSheets.module.css';

const FORM_ID = 'edit-user-form';

interface Errors {
  email?: string | undefined;
  password?: string | undefined;
  confirm?: string | undefined;
}

interface FormProps {
  user: User;
  activeKeyCount: number | undefined;
  onDone: (message: string) => void;
  onStatusChange: (status: FormStatus) => void;
}

/** What the sheet's footer needs to know about the form. */
interface FormStatus {
  busy: boolean;
  dirty: boolean;
}

function EditUserForm({ user, activeKeyCount, onDone, onStatusChange }: FormProps): React.ReactElement {
  const updateUser = useUpdateUser();
  const deleteUser = useDeleteUser();
  const confirmDelete = useArmedConfirm<true>();
  const [displayName, setDisplayName] = React.useState(user.display_name ?? '');
  const [email, setEmail] = React.useState(user.email ?? '');
  const [role, setRole] = React.useState<Role>(user.role);
  const [password, setPassword] = React.useState('');
  const [confirm, setConfirm] = React.useState('');
  // Resetting someone else's password is usually because it leaked, so their keys go too unless told otherwise.
  const [revokeKeys, setRevokeKeys] = React.useState(true);
  const [errors, setErrors] = React.useState<Errors>({});
  const [serverError, setServerError] = React.useState<string | null>(null);

  const busy = updateUser.isPending || deleteUser.isPending;

  /** Only what differs from the saved account, so an untouched field is never sent. */
  function changes(): UpdateUserRequest {
    const body: UpdateUserRequest = {};
    const name = displayName.trim();
    if (name !== (user.display_name ?? '')) body.display_name = name;
    const mail = email.trim();
    // An empty string is how the server is told to remove the email.
    if (mail !== (user.email ?? '')) body.email = mail;
    if (role !== user.role) body.role = role;
    if (password !== '') {
      body.password = password;
      if (revokeKeys) body.revoke_api_keys = true;
    }
    return body;
  }
  const dirty = Object.keys(changes()).length > 0;
  React.useEffect(() => onStatusChange({ busy, dirty }), [busy, dirty, onStatusChange]);

  async function handleSubmit(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    if (busy) return;
    setServerError(null);
    const next: Errors = {};
    if (email.trim() !== '' && !EMAIL_SHAPE.test(email.trim())) next.email = EMAIL_MESSAGE;
    if (password !== '') {
      const passwordError = validatePassword(password);
      if (passwordError !== undefined) next.password = passwordError;
      else if (password !== confirm) next.confirm = 'The two passwords do not match.';
    }
    setErrors(next);
    if (Object.keys(next).length > 0) return;
    const body = changes();
    if (Object.keys(body).length === 0) return;
    try {
      await updateUser.mutateAsync({ id: user.id, body });
      onDone(`Saved ${userLabel({ display_name: body.display_name ?? user.display_name, username: user.username })}.`);
    } catch (error) {
      setServerError(errorDetail(error, 'Could not save the changes.'));
    }
  }

  async function setSuspended(suspend: boolean): Promise<void> {
    setServerError(null);
    try {
      await updateUser.mutateAsync({ id: user.id, body: { status: suspend ? 'suspended' : 'active' } });
      onDone(`${suspend ? 'Suspended' : 'Reactivated'} ${userLabel(user)}.`);
    } catch (error) {
      setServerError(errorDetail(error, 'Could not change the account.'));
    }
  }

  async function remove(): Promise<void> {
    setServerError(null);
    try {
      await deleteUser.mutateAsync(user.id);
      onDone(`Deleted ${userLabel(user)}.`);
    } catch (error) {
      setServerError(errorDetail(error, 'Could not delete the account. The last admin cannot be removed.'));
      confirmDelete.disarm();
    }
  }

  const suspended = user.status === 'suspended';

  return (
    <>
      <form id={FORM_ID} onSubmit={(event) => void handleSubmit(event)} noValidate autoComplete="off">
        <div className={access['fields']}>
          <Input
            id="edit-user-name"
            label="Name"
            hint="Shown instead of the username."
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
          />
          <Input
            id="edit-user-email"
            label="Email"
            type="email"
            hint="Leave empty to remove it."
            value={email}
            error={errors.email}
            spellCheck={false}
            onChange={(e) => {
              setEmail(e.target.value);
              setErrors((prev) => ({ ...prev, email: undefined }));
            }}
          />
          <RoleField value={role} onChange={setRole} />
          <Disclosure summary="Reset password">
            <div className={access['fields']}>
              <Input
                id="edit-user-password"
                label="New password"
                type="password"
                hint="At least 12 characters. Tell them yourself."
                value={password}
                error={errors.password}
                autoComplete="new-password"
                onChange={(e) => {
                  setPassword(e.target.value);
                  setErrors((prev) => ({ ...prev, password: undefined }));
                }}
              />
              <Input
                id="edit-user-confirm"
                label="Confirm new password"
                type="password"
                value={confirm}
                error={errors.confirm}
                autoComplete="new-password"
                onChange={(e) => {
                  setConfirm(e.target.value);
                  setErrors((prev) => ({ ...prev, confirm: undefined }));
                }}
              />
              {password !== '' && (
                <Checkbox checked={revokeKeys} onChange={setRevokeKeys}>
                  Also revoke their API keys{activeKeyCount === undefined ? '' : ` (${activeKeyCount} active)`}
                </Checkbox>
              )}
            </div>
          </Disclosure>
        </div>
      </form>

      <div className={styles['account']} {...confirmDelete.armedProps}>
        <div className={styles['account-line']}>
          <span className={styles['account-text']}>
            {suspended ? 'Suspended. They cannot sign in.' : 'Suspending stops them signing in. Nothing is deleted.'}
          </span>
          <Button variant="secondary" size="small" disabled={busy} onClick={() => void setSuspended(!suspended)}>
            {suspended ? 'Reactivate' : 'Suspend'}
          </Button>
        </div>
        <div className={styles['account-line']}>
          <span className={styles['account-text']}>Deleting removes the account and its API keys for good.</span>
          {confirmDelete.armed === true ? (
            <Button
              variant="destructive"
              size="small"
              aria-label={`Confirm delete ${user.username}`}
              aria-busy={deleteUser.isPending || undefined}
              onClick={() => {
                // Not disabled while deleting: a disabled button would drop keyboard focus.
                if (confirmDelete.canConfirm() && !busy) void remove();
              }}
            >
              {deleteUser.isPending ? 'Deleting…' : 'Confirm delete'}
            </Button>
          ) : (
            <Button variant="destructive" size="small" disabled={busy} onClick={() => confirmDelete.arm(true)}>
              Delete user
            </Button>
          )}
        </div>
      </div>

      {serverError !== null && (
        <p className={access['error']} role="alert">
          {serverError}
        </p>
      )}
    </>
  );
}

export interface EditUserSheetProps {
  /** Who is being edited; the sheet is open while this is set. */
  user: User | null;
  /** Their active API keys, when known. */
  activeKeyCount: number | undefined;
  onClose: () => void;
  /** Called after a save, a suspend or a delete, with a line saying what happened. */
  onDone: (message: string) => void;
}

/** Change someone's name, email and role, reset their password, suspend or delete them. */
export function EditUserSheet({ user, activeKeyCount, onClose, onDone }: EditUserSheetProps): React.ReactElement {
  const [status, setStatus] = React.useState<FormStatus>({ busy: false, dirty: false });
  // The sheet leaves after `user` goes null, and its content has to stay as it was meanwhile.
  const shown = React.useRef(user);
  if (user !== null) shown.current = user;
  const current = shown.current;

  return (
    <Modal
      isOpen={user !== null}
      title="Edit user"
      description={current === null ? undefined : `Signs in as ${current.username}`}
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form={FORM_ID} disabled={!status.dirty} aria-busy={status.busy || undefined}>
            Save
          </Button>
        </>
      }
    >
      {current !== null && (
        <EditUserForm
          key={current.id}
          user={current}
          activeKeyCount={activeKeyCount}
          onDone={onDone}
          onStatusChange={setStatus}
        />
      )}
    </Modal>
  );
}
