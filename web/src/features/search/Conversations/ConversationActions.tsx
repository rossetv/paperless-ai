import React from 'react';
import { Menu, type MenuItem } from '../../../components/patterns/Menu/Menu';
import { Modal } from '../../../components/patterns/Modal/Modal';
import { Button } from '../../../components/primitives/Button/Button';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { errorDetail } from '../../../api/client';
import { useDeleteConversation } from '../../../api/hooks';
import { cn } from '../../../lib/cn';
import { plural } from '../ask';
import styles from './Conversations.module.css';

const ITEMS: ReadonlyArray<MenuItem> = [
  { id: 'rename', label: 'Rename' },
  { id: 'delete', label: 'Delete' },
];

export interface ConversationActionsProps {
  conversation: { id: string; title: string; questions: number | null };
  onRename: () => void;
  /** Called once the conversation is deleted. */
  onDeleted?: () => void;
  /** Takes the focus on arrival, as when a rename ends and the field goes. */
  autoFocus?: boolean;
  className?: string;
}

/** A conversation's Rename and Delete, behind one button; Delete asks first. */
export function ConversationActions({ conversation, onRename, onDeleted, autoFocus = false, className }: ConversationActionsProps): React.ReactElement {
  const [confirming, setConfirming] = React.useState(false);
  const remove = useDeleteConversation();
  const triggerRef = React.useRef<HTMLButtonElement | null>(null);

  React.useEffect(() => {
    if (autoFocus) triggerRef.current?.focus();
  }, [autoFocus]);

  function cancel(): void {
    if (remove.isPending) return;
    setConfirming(false);
    remove.reset();
  }

  function confirm(): void {
    remove.mutate(conversation.id, {
      onSuccess: () => {
        setConfirming(false);
        onDeleted?.();
      },
    });
  }

  const what = conversation.questions === null ? 'This conversation' : `This conversation and its ${plural(conversation.questions, 'question')}`;

  return (
    <>
      <Menu
        label={`Actions for ${conversation.title}`}
        items={ITEMS}
        className={confirming ? styles['menu-gone'] : undefined}
        onSelect={(id) => (id === 'rename' ? onRename() : setConfirming(true))}
        renderTrigger={({ ref, ...props }) => (
          <button
            type="button"
            className={cn(styles['more'], className)}
            aria-label={`Rename or delete “${conversation.title}”`}
            ref={(element) => {
              ref.current = element;
              triggerRef.current = element;
            }}
            {...props}
          >
            <Icon name="more" size="small" />
          </button>
        )}
      />
      <Modal
        isOpen={confirming}
        title="Delete conversation"
        onClose={cancel}
        footer={
          <>
            <Button variant="secondary" disabled={remove.isPending} onClick={cancel} data-autofocus>
              Cancel
            </Button>
            <Button variant="destructive" disabled={remove.isPending} onClick={confirm}>
              {remove.isPending ? 'Deleting…' : 'Delete'}
            </Button>
          </>
        }
      >
        <p className={styles['confirm']}>
          <strong className={styles['confirm-title']}>{conversation.title}</strong>
          <span>{`${what} will be deleted. This cannot be undone.`}</span>
        </p>
        {remove.error !== null && (
          <p className={styles['confirm-error']} role="alert">
            {errorDetail(remove.error, 'The conversation could not be deleted. Try again.')}
          </p>
        )}
      </Modal>
    </>
  );
}
