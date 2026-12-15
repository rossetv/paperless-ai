import React from 'react';
import { prefersReducedMotion } from '../../../lib/motion';
import type { CitedPassage } from '../../../api/ask';
import styles from './CitedPassages.module.css';

export interface CitedPassagesProps {
  passages: CitedPassage[];
  /** The citation's number in the answer, from `?cite=`. */
  cite: number | null;
  /** Scroll the first quote into view once this is true. Defaults to true. */
  autoScroll?: boolean;
}

/**
 * What the answer quoted from this document, with the page each quote
 * is on. The first quote is scrolled into view on arrival. A citation that
 * arrived without its passages (a copied link) still says why the page is open.
 */
export function CitedPassages({ passages, cite, autoScroll = true }: CitedPassagesProps): React.ReactElement | null {
  const firstRef = React.useRef<HTMLQuoteElement>(null);

  const scrolled = React.useRef(false);

  React.useEffect(() => {
    if (!autoScroll || scrolled.current) return;
    scrolled.current = true;
    // Not every environment lays out (tests), so the method may be missing.
    firstRef.current?.scrollIntoView?.({ block: 'nearest', behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
  }, [autoScroll]);

  if (passages.length === 0) {
    if (cite === null) return null;
    return (
      <section className={styles['cited']}>
        <h2 className={styles['label']}>Source {cite} of your answer</h2>
      </section>
    );
  }

  return (
    <section className={styles['cited']}>
      <h2 className={styles['label']}>Cited in your answer</h2>
      {passages.map((passage, index) => (
        <blockquote key={index} ref={index === 0 ? firstRef : undefined} className={styles['quote']}>
          <p>{passage.text}</p>
          {passage.page_hint != null && <p className={styles['page']}>Page {passage.page_hint}</p>}
        </blockquote>
      ))}
    </section>
  );
}
