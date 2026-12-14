import React, { useRef, useEffect } from 'react';
import { cn } from '../../../lib/cn';
import { summariseChanges } from '../providerSwitch';
import { Button } from '../../../components/primitives/Button/Button';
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
  /**
   * At least one changed key requires a full search-index rebuild; the caption becomes an amber
   * warning that saving will re-embed the whole library.
   */
  reindexPending?: boolean;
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
 * Sticky bottom glass bar that slides up when there are unsaved settings.
 *
 * `aria-live` announces the unsaved count as it changes. When hidden, `inert` removes the
 * buttons from the tab order and silences them for assistive tech; `aria-hidden` is deliberately
 * not used, as WAI-ARIA forbids it on containers with focusable descendants.
 */
export function SaveBar({
  dirtyCount,
  changedKeys = [],
  isPending,
  onDiscard,
  onSave,
  reindexPending = false,
}: SaveBarProps): React.ReactElement {
  const isHidden = dirtyCount === 0;
  const detail = breakdown(changedKeys);
  const barRef = useRef<HTMLDivElement>(null);

  // `inert` is not in stable @types/react; setting it imperatively avoids an `any` cast and the
  // experimental types import.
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
    <>
      <div
        ref={barRef}
        className={cn(styles['bar'], isHidden && styles['bar-hidden'])}
        data-save-bar={isHidden ? undefined : 'shown'}
        aria-live="polite"
        aria-atomic="true"
        aria-busy={isPending ? true : undefined}
      >
        <div className={styles['inner']}>
          <span className={styles['dot']} aria-hidden="true" />
          <span className={styles['message']}>
            <span className={styles['count']}>{plural(dirtyCount, 'unsaved change')}</span>
            {detail !== '' && (
              <span className={styles['breakdown']}>
                <span className={styles['separator']}> · </span>
                {detail}
              </span>
            )}
          </span>
          <span className={cn(styles['caption'], reindexPending && styles['caption-reindex'])}>
            {reindexPending
              ? 'Saving rebuilds the search index — every document will be re-embedded.'
              : 'Daemons hot-load saved settings — no restart needed'}
          </span>
          {/* Not disabled while pending: a disabled button would drop keyboard focus. */}
          <Button
            variant="secondary"
            size="small"
            className={cn(isPending && styles['pending-secondary'])}
            onClick={() => {
              if (!isPending) onDiscard();
            }}
          >
            Discard
          </Button>
          <Button
            variant="primary"
            size="small"
            className={cn(isPending && styles['pending-primary'])}
            onClick={() => {
              if (!isPending) onSave();
            }}
          >
            {isPending ? 'Saving…' : 'Save changes'}
          </Button>
        </div>
      </div>
      <div className={cn(styles['spacer'], isHidden && styles['spacer-hidden'])} aria-hidden="true" />
    </>
  );
}
