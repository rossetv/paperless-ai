import React from 'react';
import { Modal } from '../../../components/patterns/Modal/Modal';
import { Button } from '../../../components/primitives/Button/Button';
import { cn } from '../../../lib/cn';
import { readDurationToken } from '../../../lib/motion';
import { errorDetail } from '../../../api/client';
import { useCreateApiKey } from '../../../api/hooks';
import type { KeyWithUsage } from '../../../api/account';
import { KeyFields } from './KeyFields';
import { useKeyForm } from './useKeyForm';
import access from '../access.module.css';
import styles from './APIKeySheets.module.css';

const FORM_ID = 'create-key-form';

function CreateKeyForm({
  onCreated,
  onBusyChange,
}: {
  onCreated: (created: { secret: string; quota: number }) => void;
  onBusyChange: (busy: boolean) => void;
}): React.ReactElement {
  const createKey = useCreateApiKey();
  const form = useKeyForm({ name: '', scopes: ['api'] });
  const [serverError, setServerError] = React.useState<string | null>(null);

  React.useEffect(() => {
    onBusyChange(createKey.isPending);
    return () => onBusyChange(false);
  }, [createKey.isPending, onBusyChange]);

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
      onCreated({ secret: result.secret, quota: (result.api_key as KeyWithUsage).daily_token_quota ?? 0 });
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

function Reveal({
  secret,
  quota,
  askingToClose,
  onCopied,
  onKeepOpen,
  onCloseAnyway,
}: {
  secret: string;
  /** Daily token limit the server set for the key; 0 or absent means none. */
  quota: number;
  askingToClose: boolean;
  onCopied: () => void;
  onKeepOpen: () => void;
  onCloseAnyway: () => void;
}): React.ReactElement {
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
      onCopied();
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
      {quota > 0 && <p className={styles['note']}>Daily limit: {quota.toLocaleString()} tokens.</p>}
      {askingToClose && (
        <div className={styles['sure']} role="alertdialog" aria-label="Close without copying">
          <p>Close without copying? The key cannot be shown again.</p>
          <div className={styles['sure-actions']}>
            <Button variant="secondary" size="small" onClick={onKeepOpen}>
              Keep it open
            </Button>
            <Button variant="destructive" size="small" onClick={onCloseAnyway}>
              Close anyway
            </Button>
          </div>
        </div>
      )}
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
 * Make a key. Once made, the sheet shows the secret one time; a stray click does not
 * dismiss it, and the x and Escape ask first until the key was copied.
 */
export function CreateKeySheet({ isOpen, onClose }: CreateKeySheetProps): React.ReactElement {
  const [created, setCreated] = React.useState<{ secret: string; quota: number } | null>(null);
  const [askingToClose, setAskingToClose] = React.useState(false);
  // Once copied the key is safe, so the x closes the sheet without asking.
  const [copied, setCopied] = React.useState(false);
  const [busy, setBusy] = React.useState(false);

  // The secret stays while the sheet leaves, then goes, so it is never in memory
  // or on screen past the sheet that showed it.
  React.useEffect(() => {
    if (isOpen) return undefined;
    const timer = setTimeout(() => setCreated(null), readDurationToken('--duration-exit', 160));
    return () => clearTimeout(timer);
  }, [isOpen]);
  // Reopened before the exit finished: start from the form, not the old secret.
  const [wasOpen, setWasOpen] = React.useState(isOpen);
  if (isOpen !== wasOpen) {
    setWasOpen(isOpen);
    if (isOpen) setCreated(null);
    setAskingToClose(false);
    setCopied(false);
  }

  // While the key is being made the sheet stays, or its one-time secret would arrive unseen.
  // The x on a key not yet copied asks first: closing it unread loses the key for good.
  const revealing = created !== null;
  const close = busy ? () => undefined : revealing && !copied ? () => setAskingToClose(true) : onClose;
  // The sheet takes no dismissal while the key shows, so a stray click on the backdrop cannot lose
  // it; Escape is a deliberate close, so it closes as the x does, asking first until the key was copied.
  const escapeCloses = isOpen && revealing && !busy;
  React.useEffect(() => {
    if (!escapeCloses) return undefined;
    const onKey = (event: KeyboardEvent): void => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      event.preventDefault();
      if (copied) onClose();
      else setAskingToClose(!askingToClose);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [escapeCloses, copied, askingToClose, onClose]);
  return (
    <Modal
      isOpen={isOpen}
      title={revealing ? 'Key created' : 'New API key'}
      description={
        revealing
          ? 'Copy it now. It is shown only once and cannot be looked up again.'
          : 'Anything that uses the key can do what you allow here, until it expires or you revoke it.'
      }
      dismissible={!revealing && !busy}
      onClose={close}
      footer={
        revealing ? (
          <Button onClick={onClose}>Done, I&apos;ve copied it</Button>
        ) : (
          <>
            <Button variant="ghost" disabled={busy} onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" form={FORM_ID} disabled={busy} aria-busy={busy || undefined}>
              {busy ? 'Creating…' : 'Create key'}
            </Button>
          </>
        )
      }
    >
      {revealing ? (
        <Reveal
          secret={created.secret}
          quota={created.quota}
          askingToClose={askingToClose}
          onCopied={() => {
            setCopied(true);
            setAskingToClose(false);
          }}
          onKeepOpen={() => setAskingToClose(false)}
          onCloseAnyway={onClose}
        />
      ) : (
        <CreateKeyForm onCreated={setCreated} onBusyChange={setBusy} />
      )}
    </Modal>
  );
}
