import React from 'react';
import { Link } from 'react-router-dom';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { useIndexStatus, useMe, useRecentSearches, useStats } from '../../../api/hooks';
import type { IndexStatusResponse } from '../../../api/types';
import { cn } from '../../../lib/cn';
import { relativeTime } from '../../../lib/relativeTime';
import { plural } from '../ask';
import { archiveIdeas, scopedIdeas } from '../ideas';
import { useSuggestions } from '../../../api/ask';
import { useRefreshWhenIndexReady } from '../useRefreshWhenIndexReady';
import { openItems, useReadiness, type Readiness } from '../../../api/readiness';
import styles from './IdleView.module.css';

export interface IdleViewProps {
  /** Asks this question at once. */
  onAsk: (question: string) => void;
  /** The last finished answer's question, offered to go back to; null when there is none. */
  lastQuestion: string | null;
  onOpenLast: () => void;
  /** Receives the element the ask field rests on while nothing has been asked. */
  slotRef: (element: HTMLDivElement | null) => void;
  /** How many documents the next question is kept to; 0 for the whole archive. */
  scopeCount: number;
}

const RECENT_SHOWN = 3;

// These two fail whenever a configured Paperless does not answer; setup cannot fix that.
const CONNECTION_KEYS = new Set(['paperless_reachable', 'pipeline_tags']);

function setupCanFix(readiness: Readiness | undefined): boolean {
  if (readiness === undefined) return false;
  // Without a token the reachability line is a setup step too, and the token line fails beside it.
  return openItems(readiness.items).some((item) => !CONNECTION_KEYS.has(item.key));
}

function archiveLine(
  documents: number | undefined,
  indexedAt: string | null | undefined,
  index: IndexStatusResponse | undefined,
): string | null {
  // While the index is rebuilt its count starts again from nothing.
  if (index?.rebuilding != null) {
    const progress = index.sync_progress;
    return progress?.total != null
      ? `Rebuilding the index · ${progress.done.toLocaleString('en-GB')} of ${plural(progress.total, 'document')}`
      : 'Rebuilding the index';
  }
  const progress = index?.sync_progress;
  // A sync running before any has finished is the first read of the archive.
  if (progress != null && indexedAt == null) {
    return progress.total != null
      ? `Reading your documents for the first time · ${progress.done.toLocaleString('en-GB')} of ${plural(progress.total, 'document')}`
      : 'Reading your documents for the first time';
  }
  if (documents === undefined) return null;
  const when = indexedAt != null ? relativeTime(indexedAt) : '';
  return when !== '' ? `${plural(documents, 'document')} · indexed ${when}` : plural(documents, 'document');
}

/** Where a row falls in the entrance, for its stagger. */
function enterAt(index: number): React.CSSProperties {
  return { '--enter-index': index } as React.CSSProperties;
}

/**
 * The quiet start of Ask: one heading, the field, and questions drawn from
 * the archive itself, with the person's recent ones below.
 */
export function IdleView({ onAsk, lastQuestion, onOpenLast, slotRef, scopeCount }: IdleViewProps): React.ReactElement {
  useRefreshWhenIndexReady();
  const stats = useStats().data;
  const suggestions = useSuggestions().data?.suggestions ?? [];
  const recent = (useRecentSearches().data?.searches ?? []).slice(0, RECENT_SHOWN);
  const line = archiveLine(stats?.document_count, stats?.last_reconcile_at, useIndexStatus().data);
  const admin = useMe().data?.user?.role === 'admin';
  const setupLeft = setupCanFix(useReadiness({ enabled: admin }).data);

  const scoped = scopeCount > 0;
  const ideas = scoped ? scopedIdeas(scopeCount) : archiveIdeas(suggestions);
  // Rows come in one after another, top to bottom, across both lists.
  let order = 0;
  const next = (): number => order++;

  return (
    <div className={styles['idle']}>
      <div className={styles['column']}>
        <h1 className={styles['title']}>Ask your documents</h1>
        {line !== null && <p className={cn(styles['sub'], (scoped || ideas.length === 0) && styles['sub-always'])}>{line}</p>}
        <div ref={slotRef} className={styles['slot']} aria-hidden="true" />
        {admin && setupLeft && (
          <p className={styles['setup']}>
            Some of setup is still open. <Link to="/setup">Finish setup</Link>
          </p>
        )}

        {lastQuestion !== null && (
          <button type="button" className={styles['last']} onClick={onOpenLast} style={enterAt(next())}>
            <Icon name="ask" size="small" />
            <span className={styles['last-question']}>{lastQuestion}</span>
            <span className={styles['last-label']}>Last answer</span>
          </button>
        )}

        {ideas.length > 0 && (
          <section aria-labelledby="ask-suggestions" className={styles['group']}>
            <h2 id="ask-suggestions" className={styles['group-head']}>
              <span>{scoped ? (scopeCount === 1 ? 'About this document' : 'About these documents') : 'From your archive'}</span>
              {!scoped && line !== null && <span className={styles['group-stat']}>{line}</span>}
            </h2>
            <ul className={styles['list']}>
              {ideas.map((idea) => (
                <li key={idea.question} style={enterAt(next())}>
                  <button type="button" className={styles['row']} onClick={() => onAsk(idea.question)}>
                    <span className={styles['row-text']}>{idea.question}</span>
                    {idea.note !== null && <span className={styles['row-note']}>{idea.note}</span>}
                    <Icon name="arrow-up" size="small" className={styles['row-arrow']} />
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
                <li key={`${search.query}-${search.created_at}`} style={enterAt(next())}>
                  <button type="button" className={styles['row']} onClick={() => onAsk(search.query)}>
                    <span className={styles['row-text']}>{search.query}</span>
                    <span className={styles['row-note']}>{relativeTime(search.created_at)}</span>
                    <Icon name="arrow-up" size="small" className={styles['row-arrow']} />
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
