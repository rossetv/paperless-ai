import React from 'react';
import { Modal } from '../../../components/patterns/Modal/Modal';
import { Button } from '../../../components/primitives/Button/Button';

/** What the person asked for that would drop the unsaved settings. */
export type LeaveReason = 'navigate' | 'sign-out';

export interface LeaveSettingsModalProps {
  /** Mounted all the time, so closing can play out. */
  isOpen: boolean;
  reason: LeaveReason;
  /** Keep editing; also what Escape and the backdrop do. */
  onStay: () => void;
  /** Drop the unsaved edits and go on with what was asked for. */
  onLeave: () => void;
}

const COPY: Record<LeaveReason, { title: string; action: string }> = {
  navigate: { title: 'Leave without saving?', action: 'Leave' },
  'sign-out': { title: 'Sign out without saving?', action: 'Sign out' },
};

/** Asks before leaving drops unsaved settings. Stay has focus, so Enter keeps the edits. */
export function LeaveSettingsModal({ isOpen, reason, onStay, onLeave }: LeaveSettingsModalProps): React.ReactElement {
  const copy = COPY[reason];
  return (
    <Modal
      isOpen={isOpen}
      title={copy.title}
      description="Your changes to settings will be lost."
      onClose={onStay}
      footer={
        <>
          <Button variant="secondary" onClick={onLeave}>
            {copy.action}
          </Button>
          <Button onClick={onStay} data-autofocus="">
            Stay
          </Button>
        </>
      }
    />
  );
}
