import React, { useCallback, useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { Icon } from '../../primitives/Icon/Icon';
import { IconButton } from '../../primitives/IconButton/IconButton';
import { cn } from '../../../lib/cn';
import { isPhoneViewport, playExit, usePresence } from '../../../lib/motion';
import { useFocusTrap } from '../../../hooks/useFocusTrap';
import glass from '../../../styles/glass.module.css';
import motion from '../../../styles/motion.module.css';
import styles from './Modal.module.css';

let scrollLocks = 0;
let overflowBeforeLock = '';

/** Locks body scroll while any modal is open; the last one out restores it. */
function lockBodyScroll(): () => void {
  if (scrollLocks === 0) {
    overflowBeforeLock = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
  }
  scrollLocks += 1;
  return () => {
    scrollLocks -= 1;
    if (scrollLocks === 0) document.body.style.overflow = overflowBeforeLock;
  };
}

export interface ModalProps {
  /** Whether the modal is open. It stays mounted a moment after closing, to leave. */
  isOpen: boolean;
  /** Rendered as the dialog's heading and its accessible name. */
  title: string;
  /** A line under the title: what this dialog does. */
  description?: string | undefined;
  /** Called when the user dismisses the modal (close button, Escape, scrim). */
  onClose: () => void;
  /**
   * When false, Escape and scrim clicks do nothing, so only the modal's own
   * buttons close it. Focus is still trapped. Defaults to true.
   */
  dismissible?: boolean;
  /** The dialog's actions, set at its foot: Cancel then the primary action. */
  footer?: React.ReactNode;
  children?: React.ReactNode;
  className?: string;
}

function exitModal(overlay: HTMLDivElement, signal: AbortSignal): Promise<void> {
  const panel = overlay.querySelector('dialog');
  const scrim = overlay.firstElementChild;
  const panelFrames: Keyframe[] = isPhoneViewport()
    ? [{ transform: 'none' }, { transform: 'translateY(100%)' }]
    : [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'scale(0.96)' }];
  return Promise.all([
    playExit(scrim, [{ opacity: 1 }, { opacity: 0 }], signal),
    playExit(panel, panelFrames, signal),
  ]).then(() => undefined);
}

/**
 * A dialog over a dimmed page: a centred glass panel on wide screens, a sheet
 * from the bottom edge on a phone. Portalled into document.body. Focus is
 * trapped while open (via `useFocusTrap`) and restored on close; Escape and the
 * scrim call `onClose`. Body scroll is locked while open. Initial focus goes to
 * the first focusable element of the content, or to the one marked
 * `data-autofocus`. Closing takes effect at once; the exit only plays out.
 */
export function Modal({
  isOpen,
  title,
  description,
  onClose,
  dismissible = true,
  footer,
  children,
  className,
}: ModalProps): React.ReactElement | null {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = React.useId();
  const descriptionId = React.useId();
  const exit = useCallback(exitModal, []);
  const { present, leaving, ref: overlayRef } = usePresence<HTMLDivElement>(isOpen, exit);

  useFocusTrap(dialogRef, isOpen, dismissible ? onClose : undefined);

  useEffect(() => (isOpen ? lockBodyScroll() : undefined), [isOpen]);

  if (!present) return null;

  return createPortal(
    <div ref={overlayRef} className={cn(styles['overlay'], leaving && styles['leaving'])} inert={leaving}>
      <div
        className={cn(styles['scrim'], motion['fade-in'])}
        data-testid="modal-backdrop"
        aria-hidden="true"
        onClick={dismissible ? onClose : undefined}
      />

      <dialog
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description !== undefined ? descriptionId : undefined}
        className={cn(styles['panel'], glass['glass'], glass['solid'], className)}
        // tabIndex -1 lets the dialog itself take focus when nothing in it can.
        tabIndex={-1}
        open
      >
        <span className={styles['grabber']} aria-hidden="true" />
        <div className={styles['header']}>
          <h2 id={titleId} className={styles['title']}>
            {title}
          </h2>
          <IconButton label="Close" size="small" onClick={onClose} className={styles['close']}>
            <Icon name="close" size="small" />
          </IconButton>
        </div>
        {description !== undefined && (
          <p id={descriptionId} className={styles['description']}>
            {description}
          </p>
        )}

        <div className={styles['body']} data-focus-content="">
          {children}
        </div>
        {footer !== undefined && <div className={styles['footer']}>{footer}</div>}
      </dialog>
    </div>,
    document.body,
  );
}
