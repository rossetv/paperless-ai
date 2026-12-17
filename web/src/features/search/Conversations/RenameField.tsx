import React from 'react';
import { Button } from '../../../components/primitives/Button/Button';
import { Input } from '../../../components/primitives/Input/Input';
import { errorDetail } from '../../../api/client';
import { useRenameConversation } from '../../../api/hooks';
import { cn } from '../../../lib/cn';
import styles from './Conversations.module.css';

export interface RenameFieldProps {
  id: string;
  title: string;
  /** Called once the new name is saved, or the rename is cancelled. */
  onDone: () => void;
  className?: string | undefined;
}

/** The server's validation words, without the framework's prefix. */
function readable(message: string): string {
  const text = message.replace(/^Value error,\s*/i, '');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/**
 * A conversation's name, editable in place: Enter or Save keeps it, Escape or
 * Cancel leaves it as it was. The server judges the name; what it refuses is
 * said under the field.
 */
export function RenameField({ id, title, onDone, className }: RenameFieldProps): React.ReactElement {
  const [value, setValue] = React.useState(title);
  const rename = useRenameConversation();
  const fieldId = React.useId();
  const error = rename.error !== null ? readable(errorDetail(rename.error, 'The name could not be saved. Try again.')) : undefined;

  function save(event: React.FormEvent): void {
    event.preventDefault();
    if (rename.isPending) return;
    rename.mutate({ id, title: value }, { onSuccess: onDone });
  }

  return (
    <form className={cn(styles['rename'], className)} onSubmit={save}>
      <Input
        id={fieldId}
        aria-label="Conversation name"
        className={cn(styles['rename-field'])}
        value={value}
        error={error}
        autoFocus
        onFocus={(event) => event.currentTarget.select()}
        onChange={(event) => {
          setValue(event.target.value);
          if (rename.error !== null) rename.reset();
        }}
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            onDone();
          }
        }}
      />
      <div className={styles['rename-actions']}>
        <Button type="submit" size="small" disabled={rename.isPending}>
          {rename.isPending ? 'Saving…' : 'Save'}
        </Button>
        <Button variant="ghost" size="small" disabled={rename.isPending} onClick={onDone}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
