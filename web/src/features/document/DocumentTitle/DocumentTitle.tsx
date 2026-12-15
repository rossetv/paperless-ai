import React from 'react';
import styles from './DocumentTitle.module.css';

export interface DocumentTitleProps {
  /** Renders a fallback when null. */
  title: string | null;
  canEdit: boolean;
  /** Called with the trimmed title; not on Escape or when unchanged. */
  onChange: (next: string) => void;
}

/**
 * Document title heading with optional inline editing. When editable, the
 * `<h1>` holds a button that swaps to a text area; blur or Enter commits,
 * Escape reverts. A long title wraps rather than being cut.
 */
export function DocumentTitle({ title, canEdit, onChange }: DocumentTitleProps): React.ReactElement {
  const [editing, setEditing] = React.useState(false);
  const [draft, setDraft] = React.useState(title ?? '');
  const buttonRef = React.useRef<HTMLButtonElement>(null);
  const inputRef = React.useRef<HTMLTextAreaElement>(null);

  // The text area grows with the title, as the heading would.
  React.useLayoutEffect(() => {
    const input = inputRef.current;
    if (input === null) return;
    input.style.height = 'auto';
    input.style.height = `${input.scrollHeight}px`;
  }, [draft, editing]);

  // Sync the draft when the document refreshes, but never clobber an edit in progress.
  React.useEffect(() => {
    if (!editing) setDraft(title ?? '');
  }, [title, editing]);

  // Set by Enter and Escape; a blur commit leaves focus where the person put it.
  const restoreFocus = React.useRef(false);

  React.useEffect(() => {
    if (editing || !restoreFocus.current) return;
    restoreFocus.current = false;
    buttonRef.current?.focus();
  }, [editing]);

  function commit(): void {
    setEditing(false);
    const next = draft.trim();
    if (next !== (title ?? '')) onChange(next);
  }

  if (editing) {
    return (
      <h1 className={styles['title']}>
        <textarea
          ref={inputRef}
          className={styles['input']}
          value={draft}
          rows={1}
          autoFocus
          aria-label="Document title"
          // A title is one line: the text area only wraps it like the heading does.
          onChange={(e) => setDraft(e.target.value.replace(/\n/g, ' '))}
          onFocus={(e) => e.currentTarget.select()}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === 'Enter') { e.preventDefault(); restoreFocus.current = true; commit(); }
            if (e.key === 'Escape') { restoreFocus.current = true; setDraft(title ?? ''); setEditing(false); }
          }}
        />
      </h1>
    );
  }

  const text = title ?? 'Untitled document';

  if (!canEdit) return <h1 className={styles['title']}>{text}</h1>;

  return (
    <h1 className={styles['title']}>
      <button
        ref={buttonRef}
        type="button"
        className={styles['button']}
        aria-label={`Edit title: ${text}`}
        onClick={() => setEditing(true)}
      >
        {text}
      </button>
    </h1>
  );
}
