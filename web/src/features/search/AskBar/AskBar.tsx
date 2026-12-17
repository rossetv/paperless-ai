import React from 'react';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { IconButton } from '../../../components/primitives/IconButton/IconButton';
import { cn } from '../../../lib/cn';
import { prefersReducedMotion, readDurationToken } from '../../../lib/motion';
import glass from '../../../styles/glass.module.css';
import styles from './AskBar.module.css';

export const ASK_FIELD_ID = 'ask-field';

export interface AskBarProps {
  value: string;
  onChange: (value: string) => void;
  /** Called with the trimmed question; never with an empty one. */
  onSubmit: (question: string) => void;
  placeholder: string;
  /** What the question is kept to, shown as a chip in the field; null for the whole archive. */
  scopeLabel: string | null;
  /** A shorter chip text for a phone; the full label stays for screen readers. */
  scopeShortLabel?: string | null;
  onClearScope: () => void;
  /**
   * Where the field rests while there is no thread: it sits over this element.
   * Null, or an element that is not laid out (a phone hides it), keeps it at the foot.
   */
  anchor: HTMLElement | null;
  /** True once there is a thread: the field travels only when this changes. */
  docked: boolean;
  inputRef?: React.Ref<HTMLInputElement>;
  /** Why a question cannot be sent yet; the field still takes text. Null when it can. */
  waiting?: string | null;
  /** Ends the answer coming in; given, the send button becomes a Stop button. */
  onStop?: (() => void) | undefined;
}

/** Where the top of the bar fixed at the foot of the screen sits. */
function footOf(bar: HTMLElement): number {
  const bottom = Number.parseFloat(getComputedStyle(bar).bottom) || 0;
  return window.innerHeight - bottom - bar.offsetHeight;
}

function laidOut(anchor: HTMLElement | null): anchor is HTMLElement {
  return anchor !== null && anchor.getClientRects().length > 0;
}

/**
 * The one field the Ask screen is worked from: glass, floating at the foot of
 * the screen, or resting in the idle column until the first question.
 */
export function AskBar({
  value,
  onChange,
  onSubmit,
  placeholder,
  scopeLabel,
  scopeShortLabel = null,
  onClearScope,
  anchor,
  docked,
  inputRef,
  waiting = null,
  onStop,
}: AskBarProps): React.ReactElement {
  const waitingId = React.useId();
  const barRef = React.useRef<HTMLFormElement>(null);
  // Fixed, the distance from the foot of the screen up to `anchor`; in the page, the anchor's top in the bar's containing block.
  const [lift, setLift] = React.useState(0);
  const [moving, setMoving] = React.useState(false);
  const [anchored, setAnchored] = React.useState(false);
  // Resting in the column it is part of the page and scrolls with it; travelling or docked it is fixed to the screen.
  const inPage = anchored && !docked && !moving;
  // The bar's top in the document while it rests in the page, and the page's scroll as last seen, so docking can
  // start from where it was on screen: by the time it docks the answer view has taken the page back to its top.
  const restTop = React.useRef<number | null>(null);
  const scrolled = React.useRef(0);
  const wasDocked = React.useRef(docked);

  // Only asking or clearing a question travels; the resting place appearing, a resize or a scroll follows at once.
  React.useLayoutEffect(() => {
    if (wasDocked.current === docked) return undefined;
    wasDocked.current = docked;
    // Under reduced motion it is in its new place at once, and so back in the page at once.
    if (prefersReducedMotion()) return undefined;
    const bar = barRef.current;
    if (docked && bar !== null && restTop.current !== null) {
      // Fixed from this commit on: place it where the page showed it, and flush that, so the travel starts there.
      bar.style.setProperty('--lift', `${Math.round(restTop.current - scrolled.current - footOf(bar))}px`);
      void getComputedStyle(bar).translate;
    }
    setMoving(true);
    const settle = window.setTimeout(() => setMoving(false), readDurationToken('--duration-sheet', 350) + 50);
    return () => window.clearTimeout(settle);
  }, [docked]);

  React.useLayoutEffect(() => {
    const bar = barRef.current;
    if (bar === null) return undefined;
    const measure = (): void => {
      const shown = laidOut(anchor);
      setAnchored(shown);
      if (!shown) {
        restTop.current = null;
        setLift(0);
        return;
      }
      const top = anchor.getBoundingClientRect().top;
      if (inPage) {
        scrolled.current = window.scrollY;
        restTop.current = top + scrolled.current;
        const origin = (bar.offsetParent ?? document.body).getBoundingClientRect().top;
        setLift(Math.round(top - origin));
      } else {
        restTop.current = null;
        setLift(Math.round(top - footOf(bar)));
      }
    };
    measure();
    window.addEventListener('resize', measure);
    // Fixed while it travels home, it follows the page's scroll; in the page it only notes it.
    const follow = inPage
      ? (): void => {
          scrolled.current = window.scrollY;
        }
      : measure;
    window.addEventListener('scroll', follow, { passive: true });
    // The resting place moves when the column around it grows, as when suggestions arrive.
    const column = anchor?.parentElement;
    const observer = column != null && typeof ResizeObserver === 'function' ? new ResizeObserver(measure) : null;
    if (column != null) observer?.observe(column);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', measure);
      window.removeEventListener('scroll', follow);
    };
  }, [anchor, inPage]);

  const trimmed = value.trim();

  // Tabbed to, the field comes out from behind the nav. WebKit leaves a field that is on screen where it is, scroll
  // margin or not; the key's release is the one sign it was the keyboard, as asking focuses the field without a scroll.
  function reveal(event: React.KeyboardEvent<HTMLInputElement>): void {
    if (!inPage || event.key !== 'Tab') return;
    const clear = Number.parseFloat(getComputedStyle(event.currentTarget).scrollMarginTop) || 0;
    const top = event.currentTarget.getBoundingClientRect().top;
    if (top < clear) window.scrollBy({ top: top - clear, behavior: 'instant' });
  }

  function submit(event: React.FormEvent): void {
    event.preventDefault();
    if (trimmed !== '' && waiting === null) onSubmit(trimmed);
  }

  return (
    <form
      ref={barRef}
      role="search"
      aria-label="Ask"
      className={cn(glass['glass'], glass['regular'], styles['bar'], inPage && styles['in-page'], moving && styles['moving'])}
      style={{ '--lift': `${lift}px` } as React.CSSProperties}
      onSubmit={submit}
      autoComplete="off"
    >
      {scopeLabel !== null && (
        <span className={styles['chip']}>
          <span className={styles['chip-label']} title={scopeLabel}>
            {scopeShortLabel === null ? (
              scopeLabel
            ) : (
              <>
                <span aria-hidden="true">{scopeShortLabel}</span>
                <span className="visually-hidden">{scopeLabel}</span>
              </>
            )}
          </span>
          <IconButton label="Ask about every document again" size="small" onClick={onClearScope} className={styles['chip-clear']}>
            <Icon name="close" size="small" />
          </IconButton>
        </span>
      )}
      <input
        ref={inputRef}
        id={ASK_FIELD_ID}
        className={styles['input']}
        type="text"
        aria-label={placeholder}
        placeholder={waiting ?? placeholder}
        aria-describedby={waiting !== null ? waitingId : undefined}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyUp={reveal}
        enterKeyHint="send"
        spellCheck={false}
        autoComplete="off"
      />
      {waiting !== null && (
        <span id={waitingId} className="visually-hidden">
          {waiting}
        </span>
      )}
      {/* Keyed apart: one node that turned into the submit button mid-click would send the typed draft. */}
      {onStop !== undefined ? (
        <button key="stop" type="button" className={cn(styles['send'], styles['stop'])} onClick={onStop} aria-label="Stop answering">
          <span className={styles['stop-glyph']} aria-hidden="true" />
        </button>
      ) : (
        <button
          key="send"
          type="submit"
          className={styles['send']}
          disabled={trimmed === '' || waiting !== null}
          title={waiting ?? undefined}
          aria-label="Ask"
        >
          <Icon name="arrow-up" size="medium" />
        </button>
      )}
    </form>
  );
}
