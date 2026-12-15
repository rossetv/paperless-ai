import React from 'react';
import { Modal } from '../../../components/patterns/Modal/Modal';
import { Button } from '../../../components/primitives/Button/Button';
import { errorDetail } from '../../../api/client';
import { useUpdateApiKey } from '../../../api/hooks';
import type { ApiKey } from '../../../api/types';
import { formatShortDate } from '../../../lib/formatDate';
import { KeyFields } from './KeyFields';
import { useKeyForm } from './useKeyForm';
import access from '../access.module.css';

const FORM_ID = 'edit-key-form';

function EditKeyForm({
  apiKey,
  onSaved,
  onBusyChange,
}: {
  apiKey: ApiKey;
  onSaved: () => void;
  onBusyChange: (busy: boolean) => void;
}): React.ReactElement {
  const updateKey = useUpdateApiKey();
  const form = useKeyForm({ name: apiKey.name, scopes: apiKey.scopes });
  const [serverError, setServerError] = React.useState<string | null>(null);

  React.useEffect(() => onBusyChange(updateKey.isPending), [updateKey.isPending, onBusyChange]);

  async function handleSubmit(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    if (updateKey.isPending) return;
    setServerError(null);
    if (!form.validate()) return;
    try {
      await updateKey.mutateAsync({
        id: apiKey.id,
        body: {
          name: form.name.trim(),
          scopes: [...form.scopes],
          // Left out unless picked, so renaming a key cannot change how long it lasts.
          ...(form.expiryTouched ? { expires_at: form.expiresAt() } : {}),
        },
      });
      onSaved();
    } catch (error) {
      setServerError(errorDetail(error, 'Could not save the changes. Try again.'));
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
        expiryTouched={form.expiryTouched}
        onExpiryChange={form.setExpiry}
        expiryHint={
          apiKey.expires_at === null ? 'Now: never expires.' : `Now: expires ${formatShortDate(apiKey.expires_at)}.`
        }
      />
      {serverError !== null && (
        <p className={access['error']} role="alert">
          {serverError}
        </p>
      )}
    </form>
  );
}

export interface EditKeySheetProps {
  /** The key being changed; the sheet is open while this is set. */
  apiKey: ApiKey | null;
  onClose: () => void;
}

/** Rename a key or change what it may use and when it expires. The secret is never shown again. */
export function EditKeySheet({ apiKey, onClose }: EditKeySheetProps): React.ReactElement {
  const [busy, setBusy] = React.useState(false);
  // The sheet leaves after `apiKey` goes null, and its content has to stay as it was meanwhile.
  const shown = React.useRef(apiKey);
  if (apiKey !== null) shown.current = apiKey;
  const current = shown.current;

  return (
    <Modal
      isOpen={apiKey !== null}
      title="Edit API key"
      description={current === null ? undefined : `${current.key_prefix}…`}
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form={FORM_ID} aria-busy={busy || undefined}>
            Save
          </Button>
        </>
      }
    >
      {current !== null && <EditKeyForm key={current.id} apiKey={current} onSaved={onClose} onBusyChange={setBusy} />}
    </Modal>
  );
}
