import React from 'react';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { IconButton } from '../../../components/primitives/IconButton/IconButton';
import { cn } from '../../../lib/cn';
import { readDurationToken } from '../../../lib/motion';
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

/** The distance from where the bar rests at the foot of the screen up to `anchor`. */
function liftTo(bar: HTMLElement, anchor: HTMLElement | null): number {
  if (anchor === null || anchor.getClientRects().length === 0) return 0;
  const bottom = Number.parseFloat(getComputedStyle(bar).bottom) || 0;
  const rest = window.innerHeight - bottom - bar.offsetHeight;
  return Math.round(anchor.getBoundingClientRect().top - rest);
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
  const [lift, setLift] = React.useState(0);
  const [moving, setMoving] = React.useState(false);
  const wasDocked = React.useRef(docked);

  React.useLayoutEffect(() => {
    const bar = barRef.current;
    if (bar === null) return undefined;
    // Only asking or clearing a question travels; the resting place appearing, a resize or a scroll follows at once.
    let settle: number | undefined;
    if (wasDocked.current !== docked) {
      wasDocked.current = docked;
      setMoving(true);
      settle = window.setTimeout(() => setMoving(false), readDurationToken('--duration-sheet', 350) + 50);
    }
    const measure = (): void => setLift(liftTo(bar, anchor));
    measure();
    window.addEventListener('resize', measure);
    window.addEventListener('scroll', measure, { passive: true });
    // The resting place moves when the column around it grows, as when suggestions arrive.
    const column = anchor?.parentElement;
    const observer = column != null && typeof ResizeObserver === 'function' ? new ResizeObserver(measure) : null;
    if (column != null) observer?.observe(column);
    return () => {
      observer?.disconnect();
      window.clearTimeout(settle);
      window.removeEventListener('resize', measure);
      window.removeEventListener('scroll', measure);
    };
  }, [anchor, docked]);

  const trimmed = value.trim();

  function submit(event: React.FormEvent): void {
    event.preventDefault();
    if (trimmed !== '' && waiting === null) onSubmit(trimmed);
  }

  return (
    <form
      ref={barRef}
      role="search"
      aria-label="Ask"
      className={cn(glass['glass'], glass['regular'], styles['bar'], moving && styles['moving'])}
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
