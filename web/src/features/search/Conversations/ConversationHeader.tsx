import React from 'react';
import { ConversationActions } from './ConversationActions';
import { RenameField } from './RenameField';
import styles from './Conversations.module.css';

export interface ConversationHeaderProps {
  id: string;
  title: string;
  /** How many questions it holds; null while that is not known. */
  questions: number | null;
  onDeleted: () => void;
}

/** The open conversation's name over its thread, with its Rename and Delete. */
export function ConversationHeader({ id, title, questions, onDeleted }: ConversationHeaderProps): React.ReactElement {
  const [renaming, setRenaming] = React.useState(false);
  const [renamed, setRenamed] = React.useState(false);

  return (
    <header className={styles['header']}>
      <div className={styles['header-main']}>
        {renaming ? (
          <RenameField
            id={id}
            title={title}
            onDone={() => {
              setRenaming(false);
              setRenamed(true);
            }}
          />
        ) : (
          <>
            <h1 className={styles['header-title']}>{title}</h1>
            <ConversationActions
              conversation={{ id, title, questions }}
              onRename={() => setRenaming(true)}
              onDeleted={onDeleted}
              autoFocus={renamed}
            />
          </>
        )}
      </div>
    </header>
  );
}
