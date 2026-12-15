import React from 'react';
import { cn } from '../../../lib/cn';
import styles from './Paper.module.css';

export interface PaperProps {
  /** Defaults to 'article'. */
  as?: 'article' | 'div' | 'section';
  /** The page's content: text set on the page, or a page image (`fill` drops the margins for it). */
  children: React.ReactNode;
  /** No margins, for a page image that fills the sheet. */
  fill?: boolean;
  className?: string | undefined;
}

/**
 * A cream sheet of paper with an A4 shape at least, the one light surface in
 * the app: documents are read on it. Text inside is ink; a `<mark>` is a cited
 * passage and fades in its highlight.
 */
export function Paper({ as: Element = 'article', children, fill = false, className }: PaperProps): React.ReactElement {
  return <Element className={cn(styles['paper'], fill && styles['fill'], className)}>{children}</Element>;
}

export interface PaperThumbProps {
  /** An image of the first page; without one a blank sheet is drawn. */
  src?: string | undefined;
  /** Width in px. Defaults to 44; the height follows the page shape. */
  width?: number;
  className?: string | undefined;
}

/** A small page, as a thumbnail beside a document's title. Decorative: the title says what it is. */
export function PaperThumb({ src, width = 44, className }: PaperThumbProps): React.ReactElement {
  return (
    <span className={cn(styles['thumb'], className)} style={{ width }} aria-hidden="true">
      {src !== undefined && <img className={styles['thumb-image']} src={src} alt="" loading="lazy" decoding="async" />}
    </span>
  );
}
