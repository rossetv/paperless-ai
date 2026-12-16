import React from 'react';
import { createPortal } from 'react-dom';
import { useDocumentText } from '../../../api/hooks';
import { errorDetail } from '../../../api/client';
import { cn } from '../../../lib/cn';
import { COPY_FAILED, copyText } from '../../../lib/copyText';
import { prefersReducedMotion } from '../../../lib/motion';
import { Paper } from '../../../components/primitives/Paper/Paper';
import { Segmented } from '../../../components/primitives/Segmented/Segmented';
import { IconButton } from '../../../components/primitives/IconButton/IconButton';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { ErrorState } from '../../../components/patterns/ErrorState/ErrorState';
import { Toast } from '../../../components/patterns/Toast/Toast';
import { Button } from '../../../components/primitives/Button/Button';
import glass from '../../../styles/glass.module.css';
import motion from '../../../styles/motion.module.css';
import { DocumentPaper } from '../DocumentPaper/DocumentPaper';
import { findPassageMarks, pageMarkers, type MarkRange } from '../passageMarks';
import type { CitedPassage } from '../../../api/ask';
import styles from './DocumentView.module.css';

export interface DocumentViewProps {
  documentId: number;
  title: string;
  passages: CitedPassage[];
  /** Whether the page was opened from an answer's citation. */
  cited: boolean;
  /** Called once when the text has settled with nothing marked on it (none found, or it failed). */
  onUnmarked?: () => void;
}

type View = 'text' | 'page';

const VIEW_OPTIONS = [
  { value: 'page', label: 'Page' },
  { value: 'text', label: 'Text' },
];

const VIEW_KEY = 'paperless-ai.document-view';

/** The view the person chose last; storage can be blocked (private browsing), which leaves the page. */
function lastView(): View {
  try {
    return window.localStorage.getItem(VIEW_KEY) === 'text' ? 'text' : 'page';
  } catch {
    return 'page';
  }
}

function keepView(view: View): void {
  try {
    window.localStorage.setItem(VIEW_KEY, view);
  } catch {
    // Not remembered; the switch still works.
  }
}

type Piece =
  | { kind: 'text'; text: string }
  | { kind: 'mark'; text: string; mark: number; first: boolean }
  | { kind: 'page'; page: number };

/** The text cut into plain runs, marked runs and page breaks, in order. */
export function textPieces(text: string, marks: MarkRange[]): Piece[] {
  const pages = pageMarkers(text);
  const cuts = new Set<number>([0, text.length]);
  for (const r of [...marks, ...pages]) {
    cuts.add(r.start);
    cuts.add(r.end);
  }
  const sorted = [...cuts].sort((a, b) => a - b);
  const pieces: Piece[] = [];
  const begun = new Set<number>();
  for (let i = 0; i + 1 < sorted.length; i += 1) {
    const start = sorted[i] as number;
    const end = sorted[i + 1] as number;
    const page = pages.find((p) => start >= p.start && start < p.end);
    if (page !== undefined) {
      if (page.start === start) pieces.push({ kind: 'page', page: page.page });
      continue;
    }
    const mark = marks.findIndex((r) => start >= r.start && start < r.end);
    const run = text.slice(start, end);
    // A page break can cut a mark in two; its first piece is the one scrolled to.
    if (mark === -1) {
      pieces.push({ kind: 'text', text: run });
    } else {
      pieces.push({ kind: 'mark', text: run, mark, first: !begun.has(mark) });
      begun.add(mark);
    }
  }
  return pieces;
}

/** The text as it reads on the sheet: page markers gone, no run of blank lines left where one stood. */
export function readableText(text: string): string {
  return textPieces(text, [])
    .map((piece) => (piece.kind === 'page' ? '' : piece.text))
    .join('')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

function CopyTextButton({ text, onFailed }: { text: string; onFailed: () => void }): React.ReactElement {
  const [copied, setCopied] = React.useState(false);
  React.useEffect(() => {
    if (!copied) return undefined;
    const timer = window.setTimeout(() => setCopied(false), 2000);
    return () => window.clearTimeout(timer);
  }, [copied]);
  return (
    <Button
      variant="ghost"
      icon={copied ? 'check' : 'copy'}
      onClick={() => {
        void copyText(text).then((done) => (done ? setCopied(true) : onFailed()));
      }}
    >
      <span className={styles['copy-label']}>
        <span aria-live="polite">{copied ? 'Copied' : 'Copy'}</span>
        {/* The longer word sets the width, so the switch beside it does not move when the label changes. */}
        <span aria-hidden="true" className={styles['copy-sizer']}>
          Copied
        </span>
      </span>
    </Button>
  );
}

/**
 * The document on its sheet, as the page (the PDF) or as its text, with a
 * switch between them that remembers the last choice. Opened from a
 * citation, it starts on the text with the cited passages marked and a
 * control to step between them.
 */
export function DocumentView({ documentId, title, passages, cited, onUnmarked }: DocumentViewProps): React.ReactElement {
  const reading = cited && passages.length > 0;
  const [view, setView] = React.useState<View>(() => (reading ? 'text' : lastView()));
  // The text is fetched once it is first shown, and kept for switching back.
  const [textAsked, setTextAsked] = React.useState(view === 'text');
  const textQuery = useDocumentText(textAsked ? documentId : null);
  const doc = textQuery.data;
  const { marks } = React.useMemo(
    () => (doc === undefined ? { marks: [] } : findPassageMarks(doc.text, passages)),
    [doc, passages],
  );
  const [current, setCurrent] = React.useState(0);
  // The notice goes to the body: the bar's glass and the sheet's rise-in animation would each make a fixed notice sit against them, not the screen.
  const [copyFailed, setCopyFailed] = React.useState(0);
  const markRefs = React.useRef<Array<HTMLElement | null>>([]);

  const unmarked = reading && (textQuery.isError || (doc !== undefined && marks.length === 0));
  const reported = React.useRef(false);
  React.useEffect(() => {
    if (!unmarked || reported.current) return;
    reported.current = true;
    onUnmarked?.();
  }, [unmarked, onUnmarked]);

  function scrollToMark(index: number): void {
    // Not every environment lays out (tests), so the method may be missing.
    markRefs.current[index]?.scrollIntoView?.({
      block: 'center',
      behavior: prefersReducedMotion() ? 'auto' : 'smooth',
    });
  }

  // On arrival, and on coming back to the text, the current passage is in view.
  React.useEffect(() => {
    if (view === 'text' && marks.length > 0) scrollToMark(current);
    // Only when the text arrives or the view changes, not on each step.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, marks]);

  function step(by: number): void {
    const next = current + by;
    setCurrent(next);
    scrollToMark(next);
  }

  function choose(next: View): void {
    if (next === 'text') setTextAsked(true);
    setView(next);
    keepView(next);
  }

  const stepping = view === 'text' && marks.length > 1;
  const copyText = view === 'text' && doc !== undefined ? readableText(doc.text) : '';

  return (
    <div className={styles['view']}>
      <div className={cn(glass['glass'], glass['dense'], styles['bar'])}>
        <Segmented
          label="Show the document as"
          options={VIEW_OPTIONS}
          value={view}
          onChange={(v) => choose(v as View)}
        />
        {/* Kept in the layout, unreachable, until there is text to copy, so the switch does not slide when it appears. */}
        <span
          className={copyText === '' ? styles['copy-held'] : undefined}
          inert={copyText === ''}
          aria-hidden={copyText === '' ? true : undefined}
        >
          <CopyTextButton text={copyText} onFailed={() => setCopyFailed((n) => n + 1)} />
        </span>
        {/* With several passages cited its place is held from the start, so the switch does not move when the text arrives. */}
        {passages.length > 1 && (
          <div
            className={cn(styles['stepper'], !stepping && styles['copy-held'])}
            inert={!stepping}
            aria-hidden={stepping ? undefined : true}
          >
            <IconButton label="Previous passage" onClick={() => step(-1)} disabled={current === 0}>
              <Icon name="chevron-up" size="small" />
            </IconButton>
            <span className={styles['count']} aria-live="polite">
              <span className="visually-hidden">Passage </span>
              {current + 1} of {marks.length}
            </span>
            <IconButton label="Next passage" onClick={() => step(1)} disabled={current === marks.length - 1}>
              <Icon name="chevron-down" size="small" />
            </IconButton>
          </div>
        )}
      </div>
      {copyFailed > 0 &&
        createPortal(
          <Toast
            key={copyFailed}
            variant="error"
            className={cn(styles['notice'])}
            message={COPY_FAILED}
            onDismiss={() => setCopyFailed(0)}
            dismissAfterMs={6000}
          />,
          document.body,
        )}

      {view === 'page' ? (
        <DocumentPaper documentId={documentId} title={title} passages={passages} onShowText={() => choose('text')} />
      ) : textQuery.isError ? (
        <ErrorState
          message="Couldn't load the document's text."
          detail={errorDetail(textQuery.error, 'Show the page instead, or try again.')}
          retrying={textQuery.isFetching}
          onRetry={() => void textQuery.refetch()}
        />
      ) : doc === undefined ? (
        <Paper as="div">
          <p className={cn(styles['note'], motion['reveal'])} role="status">
            Loading the text
          </p>
        </Paper>
      ) : (
        <Paper className={styles['fitted']}>
          {doc.source === 'index' && (
            <p className={styles['source']}>Paperless can’t be reached, so this is the text saved in the search index.</p>
          )}
          {doc.text.trim() === '' ? (
            <p className={styles['note']}>This document has no text yet. Its page may still show it.</p>
          ) : (
            <div className={styles['text']}>
              {textPieces(doc.text, marks).map((piece, i) =>
                piece.kind === 'page' ? (
                  <span key={i} className={styles['page-break']}>
                    Page {piece.page}
                  </span>
                ) : piece.kind === 'mark' ? (
                  <mark
                    key={i}
                    ref={
                      piece.first
                        ? (el) => {
                            markRefs.current[piece.mark] = el;
                          }
                        : undefined
                    }
                    className={cn(marks.length > 1 && piece.mark !== current && styles['mark-other'])}
                  >
                    {piece.text}
                  </mark>
                ) : (
                  <React.Fragment key={i}>{piece.text}</React.Fragment>
                ),
              )}
            </div>
          )}
          {doc.truncated && (
            <p className={styles['truncated']}>
              The text stops here: the document is longer than the reader shows. Switch to Page for the rest.
            </p>
          )}
        </Paper>
      )}
    </div>
  );
}
