import React from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { documentPdfUrl } from '../../../api/client';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { Menu, type MenuItem } from '../../../components/patterns/Menu/Menu';
import { cn } from '../../../lib/cn';
import { RETURN_TO_RESULTS } from '../../search/useStreamingSearch';
import { askPath, EMPTY_FILTERS } from '../../search/useSearchUrlState';
import type { DocumentLinkState } from '../citation';
import glass from '../../../styles/glass.module.css';
import styles from './DocumentBar.module.css';

/** Which screen opened the document, and its query string, kept so going back restores it. */
export interface DocumentParent {
  screen: 'library' | 'search';
  /** The parent's own query string, such as "?tag=12" or "?q=invoice"; empty for none. */
  search: string;
}

/** Where going back leads: the library as it was left, or the answer kept from before. */
export function backHref(parent: DocumentParent): string {
  return parent.screen === 'library' ? `/library${parent.search}` : `/${parent.search}`;
}

/** Characters that are illegal in filenames across Windows, macOS, and Linux. */
const FILENAME_ILLEGAL_RE = /[/\\:*?"<>|]/g;

/** Safe "<title>.pdf" download name; "Document <id>.pdf" if the title sanitises to nothing. */
export function toDownloadFilename(title: string | null, id: number): string {
  const sanitised = (title ?? '').replace(FILENAME_ILLEGAL_RE, '').trim();
  return sanitised.length > 0 ? `${sanitised}.pdf` : `Document ${id}.pdf`;
}

export type DocumentAction = 'reclassify' | 'retranscribe' | 'delete';

export interface DocumentBarProps {
  parent: DocumentParent;
  /** Leave out while the document is loading or missing: the bar then only leads back. */
  document?: { id: number; title: string | null; paperless_url: string } | undefined;
  /** The actions offered under More; none hides it. */
  actions?: ReadonlyArray<{ id: DocumentAction; label: string; disabled?: boolean }>;
  onAction?: (action: DocumentAction) => void;
}

/**
 * The document's own bar, floating at the bottom: back to where it was opened
 * from, download, open in Paperless, the rest under More, and a question
 * kept to this document. On a phone the nav steps aside on a document, so
 * this bar is the way back.
 */
export function DocumentBar({ parent, document, actions = [], onAction }: DocumentBarProps): React.ReactElement {
  const label = parent.screen === 'library' ? 'Library' : 'Answer';
  const navigate = useNavigate();
  // Only an entry the answer opened is stepped back from, which lands where the person left it.
  // Opened cold or by a redirect, the link goes to the answer instead.
  const { state } = useLocation();
  const cameFromAnswer =
    parent.screen === 'search' && (state as DocumentLinkState | null)?.openedFromAnswer === true;
  const items: MenuItem[] = actions.map((a) => ({ id: a.id, label: a.label, disabled: a.disabled === true }));

  return (
    <nav className={cn(glass['glass'], glass['dense'], styles['bar'])} aria-label="Document">
      <Link
        to={backHref(parent)}
        state={parent.screen === 'search' ? RETURN_TO_RESULTS : undefined}
        onClick={(e) => {
          if (!cameFromAnswer || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
          e.preventDefault();
          navigate(-1);
        }}
        className={cn(styles['tool'], styles['back'])}
        aria-label={parent.screen === 'library' ? 'Back to the library' : 'Back to the answer'}
      >
        <Icon name="chevron-left" size="small" />
        <span>{label}</span>
      </Link>

      {document !== undefined && (
        <>
          <span className={styles['sep']} aria-hidden="true" />
          <a
            className={styles['tool']}
            href={documentPdfUrl(document.id)}
            download={toDownloadFilename(document.title, document.id)}
            aria-label="Download"
          >
            <Icon name="download" size="small" />
            <span className={styles['tool-label']}>Download</span>
          </a>
          <a
            className={styles['tool']}
            href={document.paperless_url}
            target="_blank"
            rel="noopener noreferrer"
            aria-label="Open in Paperless"
          >
            <Icon name="external-link" size="small" />
            <span className={styles['tool-label']}>Open in Paperless</span>
          </a>
          {items.length > 0 && onAction !== undefined && (
            <>
              <span className={styles['sep']} aria-hidden="true" />
              <Menu
                label="More actions"
                items={items}
                placement="above"
                onSelect={(id) => onAction(id as DocumentAction)}
                renderTrigger={(props) => (
                  <button type="button" className={styles['tool']} aria-label="More actions" {...props}>
                    <Icon name="more" />
                    <span className={styles['tool-label']}>More</span>
                  </button>
                )}
              />
            </>
          )}
          <span className={styles['sep']} aria-hidden="true" />
          <Link to={askPath('', EMPTY_FILTERS, [document.id])} className={cn(styles['tool'], styles['ask'])} aria-label="Ask about this">
            <Icon name="ask" size="small" />
            <span className={styles['tool-label']}>Ask about this</span>
          </Link>
        </>
      )}
    </nav>
  );
}
