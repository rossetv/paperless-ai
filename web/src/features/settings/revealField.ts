import { prefersReducedMotion } from '../../lib/motion';

export function bringIntoView(el: HTMLElement | null): void {
  // jsdom has no scrollIntoView.
  if (el === null || typeof el.scrollIntoView !== 'function') return;
  el.scrollIntoView({ block: 'center', behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
}

/** Focuses a settings field and brings it into view, opening the folded section it sits in. */
export function revealField(el: HTMLElement | null): void {
  if (el === null) return;
  const folded = el.closest('details');
  if (folded !== null && !folded.open) folded.open = true;
  el.focus({ preventScroll: true });
  bringIntoView(el);
}
