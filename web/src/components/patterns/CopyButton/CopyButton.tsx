import React from 'react';
import { cn } from '../../../lib/cn';
import { COPY_FAILED, copyText } from '../../../lib/copyText';
import { Button } from '../../primitives/Button/Button';
import styles from './CopyButton.module.css';

type CopyState = 'idle' | 'copied' | 'failed';

const COPY_LABEL: Record<CopyState, string> = { idle: 'Copy', copied: 'Copied', failed: "Couldn't copy" };

/** How long the button tells the outcome before it offers Copy again: a failure is read, so it stays longer. */
const COPY_SHOWN_MS: Record<CopyState, number> = { idle: 0, copied: 2000, failed: 4000 };

export interface CopyButtonProps {
  text: string;
  variant?: 'secondary' | 'ghost';
  className?: string | undefined;
}

/**
 * Copies `text` and says how that went on the button itself: Copied, or a
 * failure in the colour of a fault with what to do instead. Placed in a
 * narrow container, it keeps its width as it fails, and in the narrowest
 * shows only its icon until it has something to say.
 */
export function CopyButton({ text, variant = 'secondary', className }: CopyButtonProps): React.ReactElement {
  const [state, setState] = React.useState<CopyState>('idle');
  React.useEffect(() => {
    if (state === 'idle') return undefined;
    const timer = window.setTimeout(() => setState('idle'), COPY_SHOWN_MS[state]);
    return () => window.clearTimeout(timer);
  }, [state]);
  return (
    <>
      <Button
        variant={variant}
        className={cn(styles['copy'], state === 'failed' && styles['failed'], className)}
        icon={state === 'copied' ? 'check' : state === 'failed' ? 'warning' : 'copy'}
        onClick={() => {
          void copyText(text).then((done) => setState(done ? 'copied' : 'failed'));
        }}
      >
        <span className={styles['label']}>
          {state === 'failed' ? (
            <span className={styles['failed-text']}>
              <span>{COPY_LABEL.failed}</span>
              <span className={styles['hint']}>Select the text</span>
            </span>
          ) : (
            <span>{COPY_LABEL[state]}</span>
          )}
          {/* The longer word sets the width, so what sits beside it does not move between Copy and Copied. */}
          <span aria-hidden="true" className={styles['sizer']}>
            Copied
          </span>
          {/* Where there is room, a failure's two lines are held too (see the style), so the button keeps one size in every state. */}
          <span aria-hidden="true" className={cn(styles['sizer'], styles['sizer-failed'])} />
        </span>
      </Button>
      {/* Always there, so a screen reader hears what changes in it; a failure says what to do instead. */}
      <span role="status" className="visually-hidden">
        {state === 'copied' ? 'Copied' : state === 'failed' ? COPY_FAILED : ''}
      </span>
    </>
  );
}
