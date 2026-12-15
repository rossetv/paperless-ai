import React from 'react';
import { Modal } from '../../../components/patterns/Modal/Modal';
import { Button } from '../../../components/primitives/Button/Button';
import { cn } from '../../../lib/cn';
import { errorDetail } from '../../../api/client';
import { useCreateApiKey } from '../../../api/hooks';
import { KeyFields } from './KeyFields';
import { useKeyForm } from './useKeyForm';
import access from '../access.module.css';
import styles from './APIKeySheets.module.css';

const FORM_ID = 'create-key-form';

function CreateKeyForm({
  onCreated,
  onBusyChange,
}: {
  onCreated: (secret: string) => void;
  onBusyChange: (busy: boolean) => void;
}): React.ReactElement {
  const createKey = useCreateApiKey();
  const form = useKeyForm({ name: '', scopes: ['api'] });
  const [serverError, setServerError] = React.useState<string | null>(null);

  React.useEffect(() => onBusyChange(createKey.isPending), [createKey.isPending, onBusyChange]);

  async function handleSubmit(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    if (createKey.isPending) return;
    setServerError(null);
    if (!form.validate()) return;
    try {
      const result = await createKey.mutateAsync({
        name: form.name.trim(),
        scopes: [...form.scopes],
        // Nothing picked means a key that never expires.
        expires_at: form.expiresAt(),
      });
      onCreated(result.secret);
    } catch (error) {
      setServerError(errorDetail(error, 'Could not create the key. Try again.'));
    }
  }

  return (
    <form id={FORM_ID} onSubmit={(event) => void handleSubmit(event)} noValidate>
      <KeyFields
        name={form.name}
        onNameChange={form.setName}
        nameError={form.nameError}
        scopes={form.scopes}
        onToggleScope={form.toggleScope}
        scopeError={form.scopeError}
        expiryDays={form.expiryDays}
        expiryTouched={true}
        onExpiryChange={form.setExpiry}
      />
      {serverError !== null && (
        <p className={access['error']} role="alert">
          {serverError}
        </p>
      )}
    </form>
  );
}

function Reveal({ secret }: { secret: string }): React.ReactElement {
  const [copied, setCopied] = React.useState(false);
  const [copyFailed, setCopyFailed] = React.useState(false);
  const copyRef = React.useRef<HTMLButtonElement>(null);

  // The form this replaced held focus; the Copy button is the next thing to do.
  React.useEffect(() => copyRef.current?.focus(), []);
  React.useEffect(() => {
    if (!copied) return undefined;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);

  async function copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(secret);
      setCopied(true);
      setCopyFailed(false);
    } catch {
      setCopied(false);
      setCopyFailed(true);
    }
  }

  return (
    <div className={styles['reveal']}>
      <code className={styles['secret']} data-testid="key-secret">
        {secret}
      </code>
      <Button
        ref={copyRef}
        variant="secondary"
        {...(copied ? { icon: 'check' as const } : {})}
        className={cn(styles['copy'])}
        onClick={() => void copy()}
      >
        {copied ? 'Copied' : 'Copy key'}
      </Button>
      <span role="status" className="visually-hidden">
        {copied ? 'Key copied to the clipboard.' : ''}
      </span>
      {copyFailed && (
        <p className={access['error']} role="alert">
          Could not copy. Select the key above and copy it yourself before you close this.
        </p>
      )}
    </div>
  );
}

export interface CreateKeySheetProps {
  isOpen: boolean;
  onClose: () => void;
}

/**
 * Make a key. Once made, the sheet shows the secret one time and cannot be
 * dismissed except with Done, so it is not lost by a stray click.
 */
export function CreateKeySheet({ isOpen, onClose }: CreateKeySheetProps): React.ReactElement {
  const [secret, setSecret] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);

  // Cleared on opening, not on closing, so the secret stays put while the sheet leaves.
  React.useEffect(() => {
    if (isOpen) setSecret(null);
  }, [isOpen]);

  const revealing = secret !== null;
  return (
    <Modal
      isOpen={isOpen}
      title={revealing ? 'Key created' : 'New API key'}
      description={
        revealing
          ? 'Copy it now. It is shown only once and cannot be looked up again.'
          : 'Anything that uses the key can do what you allow here, until it expires or you revoke it.'
      }
      dismissible={!revealing}
      onClose={onClose}
      footer={
        revealing ? (
          <Button onClick={onClose}>Done</Button>
        ) : (
          <>
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" form={FORM_ID} aria-busy={busy || undefined}>
              {busy ? 'Creating…' : 'Create key'}
            </Button>
          </>
        )
      }
    >
      {revealing ? <Reveal secret={secret} /> : <CreateKeyForm onCreated={setSecret} onBusyChange={setBusy} />}
    </Modal>
  );
}
