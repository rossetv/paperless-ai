import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Icon } from '../../primitives/Icon/Icon';
import { IconButton } from '../../primitives/IconButton/IconButton';
import { cn } from '../../../lib/cn';
import { canAnimate, matchesMedia, playExit } from '../../../lib/motion';
import glass from '../../../styles/glass.module.css';
import styles from './Toast.module.css';

/** Below this width the toast rises at the foot of the window (see Toast.module.css). */
const AT_FOOT_QUERY = '(width < 1240px)';

/** 'info' is polite (role="status"); 'error' is assertive (role="alert"). */
export type ToastVariant = 'info' | 'error';

export interface ToastProps {
  message: string;
  variant: ToastVariant;
  /** Called on a dismiss-button click, or after `dismissAfterMs` when that is set. */
  onDismiss?: () => void;
  /**
   * If provided, the toast fires `onDismiss` automatically after this many
   * milliseconds. Has no effect without `onDismiss`.
   */
  dismissAfterMs?: number;
  className?: string;
}

/**
 * A transient notice on glass, fixed at the top right under the top bar on a wide
 * window (centred at the foot below that, above the nav or a page's bar), so it never
 * covers the nav, the wordmark, the account button, a page's title or a bar at the bottom.
 * Auto-dismisses after `dismissAfterMs` when both that and `onDismiss` are
 * provided; the countdown pauses while hovered or focused. A dismissal plays
 * a short exit, then calls `onDismiss`.
 */
export function Toast({
  message,
  variant,
  onDismiss,
  dismissAfterMs,
  className,
}: ToastProps): React.ReactElement {
  const onDismissRef = useRef(onDismiss);
  useEffect(() => {
    onDismissRef.current = onDismiss;
  }, [onDismiss]);

  const rootRef = useRef<HTMLDivElement>(null);
  const [leaving, setLeaving] = useState(false);
  const dismiss = useCallback(() => {
    if (!canAnimate()) {
      onDismissRef.current?.();
      return;
    }
    setLeaving(true);
    void playExit(rootRef.current, [
      { opacity: 1, transform: 'none' },
      // It leaves the way it came: up under the top bar, down at the window's foot.
      { opacity: 0, transform: `translateY(${matchesMedia(AT_FOOT_QUERY) ? 8 : -8}px)` },
    ]).then(() => onDismissRef.current?.());
  }, []);

  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  const paused = hovered || focused;
  const canAutoDismiss = dismissAfterMs !== undefined && onDismiss !== undefined;

  const remainingRef = useRef(dismissAfterMs ?? 0);
  useEffect(() => {
    remainingRef.current = dismissAfterMs ?? 0;
  }, [dismissAfterMs]);

  // Runs while not paused; on pause or unmount the elapsed time is taken off
  // what is left, so a resume carries on instead of starting over.
  useEffect(() => {
    if (!canAutoDismiss || paused) return undefined;

    const startedAt = Date.now();
    const timer = window.setTimeout(dismiss, remainingRef.current);
    return () => {
      window.clearTimeout(timer);
      remainingRef.current = Math.max(0, remainingRef.current - (Date.now() - startedAt));
    };
  }, [canAutoDismiss, paused, dismissAfterMs, dismiss]);

  const role = variant === 'error' ? 'alert' : 'status';

  const rootClasses = cn(styles['toast'], glass['glass'], glass['solid'], styles[variant], className);

  // On the body, so no stacking of the page it is raised from can put content over it.
  return createPortal(
    <div
      ref={rootRef}
      role={role}
      className={rootClasses}
      inert={leaving}
      onPointerEnter={(event) => {
        if (event.pointerType === 'mouse') setHovered(true);
      }}
      onPointerLeave={(event) => {
        if (event.pointerType === 'mouse') setHovered(false);
      }}
      onFocus={() => setFocused(true)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setFocused(false);
      }}
    >
      <span className={styles['dot']} aria-hidden="true" />

      <span className={styles['message']}>{message}</span>

      {onDismiss !== undefined && (
        <IconButton
          label="Dismiss notification"
          size="small"
          onClick={dismiss}
          {...(styles['dismiss-button'] !== undefined
            ? { className: styles['dismiss-button'] }
            : {})}
        >
          <Icon name="close" size="small" />
        </IconButton>
      )}
    </div>,
    document.body,
  );
}
