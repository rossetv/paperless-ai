import React, { useId, useState } from 'react';
import { errorDetail } from '../../../api/client';
import { useRebuildIndex } from '../../../api/hooks';
import { Modal } from '../../../components/patterns/Modal/Modal';
import { Button } from '../../../components/primitives/Button/Button';
import { Card } from '../../../components/primitives/Card/Card';
import { Input } from '../../../components/primitives/Input/Input';
import styles from './RebuildControl.module.css';

/** Typed to arm the rebuild, so it cannot be set off by a stray tap. */
const CONFIRM_WORD = 'REBUILD';

export interface RebuildControlProps {
  /** How many documents are indexed, to say what a rebuild redoes. */
  documentCount: number | undefined;
  /** A rebuild is already running or asked for. */
  busy: boolean;
  /** Called once the server has accepted the request. */
  onRequested: () => void;
}

/** The rebuild action and the confirm that says what it costs before anything is wiped. */
export function RebuildControl({
  documentCount,
  busy,
  onRequested,
}: RebuildControlProps): React.ReactElement {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState('');
  const rebuild = useRebuildIndex();
  const fieldId = useId();
  const armed = typed === CONFIRM_WORD;
  const what =
    documentCount === undefined
      ? 'every document'
      : `all ${documentCount.toLocaleString('en-GB')} documents`;

  function close(): void {
    setOpen(false);
    setTyped('');
    rebuild.reset();
  }

  async function confirm(): Promise<void> {
    if (!armed || rebuild.isPending) return;
    try {
      await rebuild.mutateAsync();
    } catch {
      return; // The dialog stays open and shows why.
    }
    close();
    onRequested();
  }

  return (
    <section aria-labelledby="rebuild-title" className={styles['section']}>
      <h2 id="rebuild-title" className={styles['heading']}>
        Rebuild
      </h2>
      <Card className={styles['card']}>
        <p className={styles['text']}>
          Wipe the index and read every document again. Use it after changing the search index
          model, or if search results look wrong.
        </p>
        {/* A danger colour on a button that cannot be pressed reads as an error. */}
        <Button variant={busy ? 'secondary' : 'destructive'} disabled={busy} onClick={() => setOpen(true)}>
          {busy ? 'Rebuild running' : 'Rebuild the index…'}
        </Button>
      </Card>

      <Modal
        isOpen={open}
        title="Rebuild the whole index?"
        description="This cannot be undone or paused."
        onClose={close}
        footer={
          <>
            <Button variant="ghost" onClick={close}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              disabled={!armed || rebuild.isPending}
              onClick={() => void confirm()}
            >
              {rebuild.isPending ? 'Starting…' : 'Rebuild now'}
            </Button>
          </>
        }
      >
        <div className={styles['body']}>
          <ul className={styles['costs']}>
            <li>
              The index is wiped and {what} are read and indexed again. A paid search index provider
              charges for that.
            </li>
            <li>It takes about as long as the first sync did: hours for a large library.</li>
            <li>Until it finishes, search finds only the documents indexed so far.</li>
          </ul>
          <Input
            id={fieldId}
            label={`Type ${CONFIRM_WORD} to confirm`}
            value={typed}
            autoComplete="off"
            autoCapitalize="characters"
            spellCheck={false}
            onChange={(event) => setTyped(event.target.value)}
          />
          {rebuild.isError && (
            <p className={styles['error']} role="alert">
              {errorDetail(rebuild.error, 'Could not start the rebuild. Try again.')}
            </p>
          )}
        </div>
      </Modal>
    </section>
  );
}
