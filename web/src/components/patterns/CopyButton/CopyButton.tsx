import React from 'react';
import glass from '../../../styles/glass.module.css';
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
 * Copies `text` and says how that went: Copied on the button, or on a
 * failure the button turns the colour of a fault and a small callout beside
 * it says what to do instead. The button never changes size, so nothing
 * beside it moves; in the narrowest containers it shows only its icon.
 */
export function CopyButton({ text, variant = 'secondary', className }: CopyButtonProps): React.ReactElement {
  const [state, setState] = React.useState<CopyState>('idle');
  const anchor = React.useRef<HTMLSpanElement>(null);
  const callout = React.useRef<HTMLSpanElement>(null);
  const [above, setAbove] = React.useState(false);
  React.useEffect(() => {
    if (state === 'idle') return undefined;
    const timer = window.setTimeout(() => setState('idle'), COPY_SHOWN_MS[state]);
    return () => window.clearTimeout(timer);
  }, [state]);
  // Before it is drawn: keep the callout on screen, flipping above the button when there is no room below.
  React.useLayoutEffect(() => {
    const box = callout.current;
    const host = anchor.current;
    if (state !== 'failed' || box === null || host === null) return;
    box.style.setProperty('--nudge', '0px');
    const place = host.getBoundingClientRect();
    const size = box.getBoundingClientRect();
    const margin = 8;
    const room = document.documentElement.clientWidth - margin;
    const nudge = Math.max(Math.min(0, room - (place.left + size.width)), margin - place.left);
    box.style.setProperty('--nudge', `${nudge}px`);
    setAbove(place.bottom + size.height + 96 > window.innerHeight && place.top - size.height - margin > 0);
  }, [state]);
  return (
    <span ref={anchor} className={styles['anchor']}>
      <Button
        variant={variant}
        className={cn(styles['copy'], state === 'failed' && styles['failed'], className)}
        icon={state === 'copied' ? 'check' : state === 'failed' ? 'warning' : 'copy'}
        onClick={() => {
          void copyText(text).then((done) => setState(done ? 'copied' : 'failed'));
        }}
      >
        <span className={styles['label']}>
          <span>{state === 'copied' ? COPY_LABEL.copied : COPY_LABEL.idle}</span>
          <span aria-hidden="true" className={styles['sizer']}>
            {COPY_LABEL.copied}
          </span>
        </span>
      </Button>
      <span
        ref={callout}
        aria-hidden="true"
        className={cn(glass['glass'], glass['solid'], styles['callout'], above && styles['above'], state === 'failed' && styles['shown'])}
      >
        <span>{COPY_LABEL.failed}</span>
        <span className={styles['hint']}>Select the text</span>
      </span>
      {/* Always there, so a screen reader hears what changes in it; a failure says what to do instead. */}
      <span role="status" className="visually-hidden">
        {state === 'copied' ? 'Copied' : state === 'failed' ? COPY_FAILED : ''}
      </span>
    </span>
  );
}
