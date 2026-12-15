import React from 'react';
import { PaperThumb } from '../../../components/primitives/Paper/Paper';
import { documentThumbUrl } from '../../../api/client';
import { formatShortDate } from '../../../lib/formatDate';
import { cn } from '../../../lib/cn';
import type { AskSource } from '../../../api/ask';
import styles from './SourceNotes.module.css';

export interface SourceNotesProps {
  sources: readonly AskSource[];
  /** Opens the source with this 1-based number. */
  onOpen: (n: number) => void;
  /** The source a citation in the answer points at, shown lit. */
  pointed?: number | null;
  /** Brings the notes in one after another, for an answer that has just arrived. */
  reveal?: boolean;
}

function meta(source: AskSource): string {
  const date = source.created !== null ? formatShortDate(source.created) : null;
  return [source.correspondent, date !== '—' ? date : null].filter((part) => part !== null && part !== '').join(' · ');
}

/**
 * The answer's sources beside it (below it on narrower screens): each with
 * its number, title, sender and date, and the passages the answer used.
 */
export function SourceNotes({ sources, onOpen, pointed = null, reveal = false }: SourceNotesProps): React.ReactElement {
  return (
    <section className={styles['notes']} aria-label="Sources">
      <h3 className={styles['heading']}>Sources</h3>
      <ol className={styles['list']}>
        {sources.map((source, i) => {
          const n = i + 1;
          const title = source.title ?? `Document ${source.document_id}`;
          const passages = (source.passages ?? []).filter((p) => p.text.trim() !== '');
          const line = meta(source);
          return (
            <li
              key={source.document_id}
              className={cn(styles['item'], reveal && styles['reveal'])}
              style={reveal ? ({ '--i': i } as React.CSSProperties) : undefined}
            >
              <button
                type="button"
                className={cn(styles['source'], pointed === n && styles['pointed'])}
                onClick={() => onOpen(n)}
              >
                <PaperThumb src={documentThumbUrl(source.document_id)} className={styles['thumb']} />
                <span className={styles['body']}>
                  <span className={styles['title']}>
                    <span className={styles['n']}>
                      <span className="visually-hidden">Source </span>
                      {n}
                    </span>
                    {title}
                  </span>
                  {line !== '' && <span className={styles['meta']}>{line}</span>}
                  {passages.length > 0 ? (
                    passages.map((passage, p) => (
                      <span key={p} className={styles['passage']}>
                        {passage.text}
                      </span>
                    ))
                  ) : source.snippet.trim() !== '' ? (
                    <span className={styles['snippet']}>{source.snippet}</span>
                  ) : null}
                </span>
              </button>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
