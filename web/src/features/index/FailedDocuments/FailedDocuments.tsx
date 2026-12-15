import React, { useState } from 'react';
import { documentPdfUrl } from '../../../api/client';
import { Button } from '../../../components/primitives/Button/Button';
import { Card } from '../../../components/primitives/Card/Card';
import { relativeTime } from '../../../lib/relativeTime';
import type { FailedDocument } from '../../../api/types';
import { failureReason, formatWhen } from '../format';
import styles from './FailedDocuments.module.css';

/** Rows shown before "Show all", so a library with hundreds of failures stays a page you can scan. */
const FIRST_ROWS = 20;
/** A reason longer than this is cut to a few lines until it is opened. */
const LONG_REASON = 180;

function Reason({ text, quiet = false }: { text: string; quiet?: boolean }): React.ReactElement {
  const [open, setOpen] = useState(false);
  const long = text.length > LONG_REASON;
  return (
    <>
      <p
        className={styles['reason']}
        data-clamped={long && !open ? '' : undefined}
        data-quiet={quiet ? '' : undefined}
      >
        {text}
      </p>
      {long && (
        <button
          type="button"
          className={styles['more']}
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {open ? 'Show less' : 'Show more'}
        </button>
      )}
    </>
  );
}

/** The plain reason when there is one, with the recorded text below it, quieter. */
function FailureReason({ raw }: { raw: string }): React.ReactElement {
  const plain = failureReason(raw);
  if (plain === null) return <Reason text={raw} />;
  return (
    <>
      <p className={styles['reason']}>{plain}</p>
      <Reason text={raw} quiet />
    </>
  );
}

function FailedRow({ doc, isAdmin }: { doc: FailedDocument; isAdmin: boolean }): React.ReactElement {
  const name = doc.title ?? `Document ${doc.document_id}`;
  const attempted = doc.last_attempt_at ?? null;
  return (
    <li className={styles['item']}>
      <div className={styles['top']}>
        <span className={styles['name']}>{name}</span>
        <a
          className={styles['view']}
          href={documentPdfUrl(doc.document_id)}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`View PDF of document ${doc.document_id}: ${name}`}
        >
          View PDF
        </a>
      </div>
      <p className={styles['meta']}>
        <span>#{doc.document_id}</span>
        <span>
          Failed {doc.failure_count.toLocaleString('en-GB')}{' '}
          {doc.failure_count === 1 ? 'time' : 'times'}
        </span>
        {attempted !== null && (
          <time dateTime={attempted} title={formatWhen(attempted)}>
            Last tried {relativeTime(attempted)}
          </time>
        )}
        {doc.dead_lettered === true && (
          <span className={styles['gave-up']}>Not retried automatically</span>
        )}
      </p>
      {isAdmin &&
        (doc.last_error != null && doc.last_error !== '' ? (
          <FailureReason raw={doc.last_error} />
        ) : (
          <p className={styles['no-reason']}>No reason recorded.</p>
        ))}
    </li>
  );
}

export interface FailedDocumentsProps {
  documents: FailedDocument[];
  /** Admins see the reason and can retry. */
  isAdmin: boolean;
  retrying: boolean;
  onRetry: () => void;
  /** A rebuild clears the list, so older failures in the history are not in it. */
  rebuilding?: boolean;
}

/**
 * Documents the indexer could not index, with when it last tried and, for an
 * admin, why. Retry asks the indexer to try all of them again.
 */
export function FailedDocuments({
  documents,
  isAdmin,
  retrying,
  onRetry,
  rebuilding = false,
}: FailedDocumentsProps): React.ReactElement {
  const [showAll, setShowAll] = useState(false);
  const shown = showAll ? documents : documents.slice(0, FIRST_ROWS);

  return (
    <section aria-labelledby="failed-title" className={styles['section']}>
      <div className={styles['head']}>
        <h2 id="failed-title" className={styles['heading']}>
          Failed documents
          {documents.length > 0 && (
            <span className={styles['count']}>{documents.length.toLocaleString('en-GB')}</span>
          )}
        </h2>
        {isAdmin && documents.length > 0 && (
          <Button
            variant="secondary"
            size="small"
            icon="arrows-rotate"
            disabled={retrying}
            onClick={onRetry}
          >
            {retrying ? 'Asking…' : 'Retry all'}
          </Button>
        )}
      </div>
      {documents.length === 0 ? (
        <p className={styles['empty']}>
          {rebuilding ? 'None so far. The list starts again with the rebuild.' : 'No failed documents.'}
        </p>
      ) : (
        <Card padding="none">
          <ul className={styles['list']}>
            {shown.map((doc) => (
              <FailedRow key={doc.document_id} doc={doc} isAdmin={isAdmin} />
            ))}
          </ul>
          {documents.length > FIRST_ROWS && (
            <div className={styles['foot']}>
              <Button variant="ghost" size="small" onClick={() => setShowAll(!showAll)}>
                {showAll ? 'Show fewer' : `Show all ${documents.length.toLocaleString('en-GB')}`}
              </Button>
            </div>
          )}
        </Card>
      )}
    </section>
  );
}
