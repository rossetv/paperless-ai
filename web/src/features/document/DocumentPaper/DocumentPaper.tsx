import React from 'react';
import { documentPdfUrl, documentThumbUrl } from '../../../api/client';
import { cn } from '../../../lib/cn';
import { Paper } from '../../../components/primitives/Paper/Paper';
import { Button } from '../../../components/primitives/Button/Button';
import { PdfFrame } from '../../../components/primitives/PdfFrame/PdfFrame';
import type { CitedPassage } from '../../../api/ask';
import { pdfViewerFragment } from '../citation';
import { usePhoneViewport } from '../../../hooks/usePhoneViewport';
import styles from './DocumentPaper.module.css';

export interface DocumentPaperProps {
  documentId: number;
  /** Names the PDF frame for assistive tech. */
  title: string;
  /** The viewer opens at the first passage's page. */
  passages: CitedPassage[];
  /** Shows the document's text instead; offered when the page cannot be shown. */
  onShowText?: (() => void) | undefined;
}

/**
 * The document as a cream sheet: its first page at once, then the PDF itself
 * over it, read in the browser's own viewer. Phone browsers show a framed PDF
 * badly or not at all, so there the page links to the PDF instead.
 */
export function DocumentPaper({ documentId, title, passages, onShowText }: DocumentPaperProps): React.ReactElement {
  const phone = usePhoneViewport();
  const [failed, setFailed] = React.useState(false);
  // Each try mounts a fresh frame, which asks for the PDF again.
  const [attempt, setAttempt] = React.useState(0);
  const [thumbGone, setThumbGone] = React.useState(false);
  const pdfUrl = documentPdfUrl(documentId);

  return (
    <Paper as="div" fill className={styles['paper']}>
      <div className={styles['sheet']}>
        {!thumbGone && (
          <img
            className={styles['thumb']}
            src={documentThumbUrl(documentId)}
            alt=""
            decoding="async"
            onError={() => setThumbGone(true)}
          />
        )}
        {phone ? (
          <a className={styles['open']} href={pdfUrl} target="_blank" rel="noopener noreferrer">
            <span className={styles['open-label']}>Open the PDF</span>
          </a>
        ) : (
          !failed && (
            <PdfFrame
              key={attempt}
              src={`${pdfUrl}${pdfViewerFragment(passages)}`}
              title={`${title} PDF`}
              onLoadError={() => setFailed(true)}
              className={cn(styles['frame'])}
            />
          )
        )}
        {failed && !phone && (
          <div className={styles['failed']} role="alert">
            <p className={styles['failed-title']}>Couldn't load the preview</p>
            <p className={styles['failed-detail']}>Paperless did not send the page. Try again, or read the document's text here.</p>
            <div className={styles['failed-actions']}>
              <Button
                variant="secondary"
                onClick={() => {
                  setFailed(false);
                  setAttempt((n) => n + 1);
                }}
              >
                Try again
              </Button>
              {onShowText !== undefined && (
                <Button variant="secondary" onClick={onShowText}>
                  Show the text
                </Button>
              )}
            </div>
          </div>
        )}
      </div>
    </Paper>
  );
}
