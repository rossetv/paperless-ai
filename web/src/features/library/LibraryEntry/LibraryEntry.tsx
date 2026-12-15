import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { documentThumbUrl } from '../../../api/client';
import type { LibraryDocument } from '../../../api/types';
import { cn } from '../../../lib/cn';
import { formatShortDate, isoDateOnly } from '../../../lib/formatDate';
import type { SortKey } from '../LibraryScreen/librarySort';
import type { LibraryView } from '../LibraryScreen/useLibraryUrlState';
import styles from './LibraryEntry.module.css';

export interface LibraryEntryProps {
  document: LibraryDocument;
  /** Where the entry opens: the document route with the library's own URL state kept. */
  to: string;
  view: LibraryView;
  /** What the list is ordered by. What the group heading already says is left out of the row. */
  sort: SortKey;
  /** Called as the entry is opened, before the route changes. */
}

function pagesLabel(count: number | null): string | null {
  if (count === null) return null;
  return count === 1 ? '1 page' : `${count} pages`;
}

function LibraryEntryInner({ document, to, view, sort }: LibraryEntryProps): React.ReactElement {
  const [imageFailed, setImageFailed] = useState(false);
  const title = document.title ?? 'Untitled document';
  const sender = document.correspondent ?? 'Unknown sender';
  const type = document.document_type;
  const inGutter = view === 'list' && sort === 'sender';
  // The month heading already carries the year, so a row under it only needs the day.
  const fullDate = formatShortDate(document.created);
  const date = sort === 'created' ? fullDate.replace(/ \d{4}$/, '') : fullDate;
  const sub = inGutter ? pagesLabel(document.page_count) : sender;

  return (
    <Link to={to} className={cn(styles['entry'], view === 'grid' && styles['grid'])}>
      <span className={styles['thumb']}>
        {!imageFailed && (
          <img
            src={documentThumbUrl(document.id)}
            alt=""
            loading="lazy"
            decoding="async"
            onError={() => setImageFailed(true)}
          />
        )}
      </span>
      <span className={styles['text']}>
        <span className={styles['title']}>{title}</span>
        {sub !== null && (
          <span className={styles['sub']}>
            {sub}
            {type !== null && sort !== 'type' && view === 'list' && (
              <span className={styles['phone-kind']}>{` · ${type}`}</span>
            )}
          </span>
        )}
      </span>
      {view === 'list' && type !== null && sort !== 'type' && <span className={styles['kind']}>{type}</span>}
      <time className={styles['date']} dateTime={isoDateOnly(document.created)} aria-label={fullDate}>
        {date}
      </time>
    </Link>
  );
}

/** One document in the ledger, as a row or as a card; memoised so a refetch with no change repaints nothing. */
export const LibraryEntry = React.memo(LibraryEntryInner);
