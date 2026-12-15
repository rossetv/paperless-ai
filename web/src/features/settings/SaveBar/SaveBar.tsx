import React, { useRef, useEffect } from 'react';
import { cn } from '../../../lib/cn';
import { summariseChanges } from '../providerSwitch';
import { Button } from '../../../components/primitives/Button/Button';
import glass from '../../../styles/glass.module.css';
import styles from './SaveBar.module.css';

export interface SaveBarProps {
  /** Number of fields with unsaved changes. Hidden when this is zero. */
  dirtyCount: number;
  /**
   * The changed keys. When some are providers, models or efforts the message itemises them
   * after the count; other changes are only counted.
   */
  changedKeys?: readonly string[];
  isPending: boolean;
  onDiscard: () => void;
  onSave: () => void;
  /** A changed key rebuilds the search index: the bar says so and Save says what it will do. */
  reindexPending?: boolean;
  /**
   * A provider something runs on has no key or address, so a save would be refused: the bar
   * says so ("Ollama needs an address") and offers the action that goes to the field ("Add
   * address") where Save would be.
   */
  missingKey?: { message: string; action: string; onFix: () => void } | undefined;
}

function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? '' : 's'}`;
}

/** "5 providers, 5 models" for the changes that switch provider, or '' when none do. */
function breakdown(changedKeys: readonly string[]): string {
  const { providers, models, efforts } = summariseChanges(changedKeys);
  return [
    providers > 0 ? plural(providers, 'provider') : '',
    models > 0 ? plural(models, 'model') : '',
    efforts > 0 ? plural(efforts, 'effort') : '',
  ]
    .filter((part) => part !== '')
    .join(', ');
}

/**
 * The floating glass bar that rises when settings have unsaved changes.
 *
 * `aria-live` announces the message as it changes. While hidden, `inert` takes the buttons out
 * of the tab order and silences them; `aria-hidden` is not used, as it is forbidden on
 * containers with focusable descendants.
 */
export function SaveBar({
  dirtyCount,
  changedKeys = [],
  isPending,
  onDiscard,
  onSave,
  reindexPending = false,
  missingKey,
}: SaveBarProps): React.ReactElement {
  const isHidden = dirtyCount === 0;
  const detail = breakdown(changedKeys);
  const barRef = useRef<HTMLDivElement>(null);
  const blocked = missingKey !== undefined;

  // `inert` is not in stable @types/react; setting it imperatively avoids a cast.
  useEffect(() => {
    const el = barRef.current;
    if (el === null) return;
    if (isHidden) {
      el.setAttribute('inert', '');
    } else {
      el.removeAttribute('inert');
    }
  }, [isHidden]);

  return (
    <div
      ref={barRef}
      className={cn(glass['glass'], glass['dense'], styles['bar'], isHidden && styles['hidden'])}
      data-save-bar={isHidden ? undefined : 'shown'}
      aria-live="polite"
      aria-atomic="true"
      aria-busy={isPending ? true : undefined}
    >
      <p className={styles['message']}>
        {blocked ? (
          <span>{missingKey.message}</span>
        ) : (
          <span className={styles['summary']} data-short={plural(dirtyCount, 'change')}>
            <span className={styles['count']}>{plural(dirtyCount, 'unsaved change')}</span>
            {detail !== '' && <span className={styles['breakdown']}> · {detail}</span>}
          </span>
        )}
        {reindexPending && !blocked && (
          <span className={styles['reindex']}>Saving re-indexes every document</span>
        )}
      </p>
      {/* Neither button is disabled while saving: a disabled button would drop keyboard focus. */}
      <Button
        variant="ghost"
        size="small"
        className={styles['discard']}
        onClick={() => {
          if (!isPending) onDiscard();
        }}
      >
        Discard
      </Button>
      {blocked ? (
        <Button variant="primary" size="small" className={styles['save']} onClick={missingKey.onFix}>
          {missingKey.action}
        </Button>
      ) : (
        <Button
          variant="primary"
          size="small"
          className={cn(styles['save'], isPending && styles['waiting'])}
          onClick={() => {
            if (!isPending) onSave();
          }}
        >
          {isPending ? 'Saving…' : reindexPending ? 'Save and re-index' : 'Save'}
        </Button>
      )}
    </div>
  );
}
