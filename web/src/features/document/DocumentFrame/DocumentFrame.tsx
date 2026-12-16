import React from 'react';
import { cn } from '../../../lib/cn';
import { matchesMedia } from '../../../lib/motion';
import motion from '../../../styles/motion.module.css';
import styles from './DocumentFrame.module.css';

/** Wide enough for the details beside the page; the stylesheet's breakpoint says the same. */
const BESIDE_QUERY = '(width >= 1240px)';

function subscribeBeside(onChange: () => void): () => void {
  if (typeof window.matchMedia !== 'function') return () => undefined;
  const list = window.matchMedia(BESIDE_QUERY);
  list.addEventListener('change', onChange);
  return () => list.removeEventListener('change', onChange);
}

/** Whether the details sit beside the page rather than below it, following a resize. */
export function useDetailsBeside(): boolean {
  return React.useSyncExternalStore(subscribeBeside, () => matchesMedia(BESIDE_QUERY), () => false);
}

export interface DocumentFrameProps {
  /** The page, in the reading column every screen hangs on. */
  paper: React.ReactNode;
  /** What is known about the document: beside the page where there is room, below it where not. */
  side?: React.ReactNode;
  bar: React.ReactNode;
}

/**
 * The document screen's layout, shared by the document and its loading and
 * error states so the page arrives the same way each time: the sheet rises
 * into place and its details follow.
 */
export function DocumentFrame({ paper, side, bar }: DocumentFrameProps): React.ReactElement {
  return (
    <div className={styles['frame']}>
      <div className={cn(styles['page'], motion['rise-in'])}>{paper}</div>
      {side !== undefined && <div className={cn(styles['side'], styles['side-in'])}>{side}</div>}
      {bar}
    </div>
  );
}
