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

/** The fixed bars (the top row, the nav, the fades, the Ask and document bars) are the only things the note can land under. */
const FIXED_BARS = `header, .${glass['glass']}, div[aria-hidden="true"]`;

interface Bar {
  top: number;
  bottom: number;
}

/**
 * The fixed bars that are drawn and that the note, spanning `left`..`right`, would sit under. What is fixed is
 * read from the page, so a bar that moves or grows is counted; one that is hidden, or that is out to the side, is not.
 */
function barsOver(host: Element, left: number, right: number): Bar[] {
  const bars: Bar[] = [];
  for (const el of document.body.querySelectorAll(FIXED_BARS)) {
    if (el.contains(host)) continue;
    const style = getComputedStyle(el);
    if (style.position !== 'fixed' || style.visibility === 'hidden' || Number.parseFloat(style.opacity) === 0) continue;
    const r = el.getBoundingClientRect();
    // Not a backdrop that spans the screen, not something with no extent, not beside the note.
    if (r.height === 0 || r.width === 0 || r.height > window.innerHeight / 2) continue;
    if (r.right <= left || r.left >= right) continue;
    bars.push({ top: r.top, bottom: r.bottom });
  }
  return bars;
}

/** How much of a note of `height` whose top is at `top` is off the screen or under a bar. */
function covered(top: number, height: number, bars: Bar[]): number {
  const bottom = top + height;
  let hidden = Math.max(0, -top) + Math.max(0, bottom - window.innerHeight);
  for (const bar of bars) hidden += Math.max(0, Math.min(bottom, bar.bottom) - Math.max(top, bar.top));
  return hidden;
}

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
  React.useEffect(() => {
    if (state === 'idle') return undefined;
    const timer = window.setTimeout(() => setState('idle'), COPY_SHOWN_MS[state]);
    return () => window.clearTimeout(timer);
  }, [state]);
  // Before it is drawn: keep the callout on screen and clear of the fixed bars, below the button or, when
  // there is no room, above it.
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
    const bars = barsOver(host, place.left + nudge, place.left + nudge + size.width);
    const below = covered(place.bottom + margin, size.height, bars);
    const above = covered(place.top - margin - size.height, size.height, bars);
    // Below the button, and above it only when that is clearer.
    if (below === 0 || above >= below) delete box.dataset['above'];
    else box.dataset['above'] = '';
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
        className={cn(glass['glass'], glass['solid'], styles['callout'], state === 'failed' && styles['shown'])}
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
