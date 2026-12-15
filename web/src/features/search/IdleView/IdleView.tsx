import React from 'react';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { useRecentSearches, useStats } from '../../../api/hooks';
import { cn } from '../../../lib/cn';
import { relativeTime } from '../../../lib/relativeTime';
import { plural } from '../ask';
import { useSuggestions } from '../useSuggestions';
import styles from './IdleView.module.css';

export interface IdleViewProps {
  /** Asks this question at once. */
  onAsk: (question: string) => void;
  /** The last finished answer's question, offered to go back to; null when there is none. */
  lastQuestion: string | null;
  onOpenLast: () => void;
  /** Receives the element the ask field rests on while nothing has been asked. */
  slotRef: (element: HTMLDivElement | null) => void;
}

const RECENT_SHOWN = 3;

function archiveLine(documents: number | undefined, indexedAt: string | null | undefined): string | null {
  if (documents === undefined) return null;
  const when = indexedAt != null ? relativeTime(indexedAt) : '';
  return when !== '' ? `${plural(documents, 'document')} · indexed ${when}` : plural(documents, 'document');
}

/**
 * The quiet start of Ask: one heading, the field, and questions drawn from
 * the archive itself, with the person's recent ones below.
 */
export function IdleView({ onAsk, lastQuestion, onOpenLast, slotRef }: IdleViewProps): React.ReactElement {
  const stats = useStats().data;
  const suggestions = useSuggestions().data?.suggestions ?? [];
  const recent = (useRecentSearches().data?.searches ?? []).slice(0, RECENT_SHOWN);
  const line = archiveLine(stats?.document_count, stats?.last_reconcile_at);

  return (
    <div className={styles['idle']}>
      <div className={styles['column']}>
        <h1 className={styles['title']}>Ask your documents</h1>
        {line !== null && <p className={cn(styles['sub'], suggestions.length === 0 && styles['sub-always'])}>{line}</p>}
        <div ref={slotRef} className={styles['slot']} aria-hidden="true" />

        {lastQuestion !== null && (
          <button type="button" className={styles['last']} onClick={onOpenLast}>
            <Icon name="ask" size="small" />
            <span className={styles['last-question']}>{lastQuestion}</span>
            <span className={styles['last-label']}>Last answer</span>
          </button>
        )}

        {suggestions.length > 0 && (
          <section aria-labelledby="ask-suggestions" className={styles['group']}>
            <h2 id="ask-suggestions" className={styles['group-head']}>
              <span>From your archive</span>
              {line !== null && <span className={styles['group-stat']}>{line}</span>}
            </h2>
            <ul className={styles['list']}>
              {suggestions.map((suggestion) => (
                <li key={suggestion.question}>
                  <button type="button" className={styles['row']} onClick={() => onAsk(suggestion.question)}>
                    {suggestion.question}
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}

        {recent.length > 0 && (
          <section aria-labelledby="ask-recent" className={styles['group']}>
            <h2 id="ask-recent" className={styles['group-head']}>
              <span>Asked before</span>
            </h2>
            <ul className={styles['list']}>
              {recent.map((search) => (
                <li key={`${search.query}-${search.created_at}`}>
                  <button type="button" className={styles['row']} onClick={() => onAsk(search.query)}>
                    <span className={styles['row-text']}>{search.query}</span>
                    <span className={styles['row-note']}>{relativeTime(search.created_at)}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </div>
  );
}
