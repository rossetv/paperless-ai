import React from 'react';
import { canAnimate, prefersReducedMotion, readDurationToken } from '../../../lib/motion';
import styles from './AskScreen.module.css';

interface Departure {
  copy: HTMLElement;
  parent: HTMLElement;
}

/**
 * Gives each element of `copy` that is caught mid-entrance in `element` the look it has at this
 * moment, since the copy's own entrances do not play.
 */
function holdAsShown(element: HTMLElement, copy: HTMLElement): void {
  if (typeof element.getAnimations !== 'function') return;
  const moving = new Set<Element>();
  for (const animation of element.getAnimations({ subtree: true })) {
    const target = animation.effect instanceof KeyframeEffect ? animation.effect.target : null;
    if (target !== null) moving.add(target);
  }
  if (moving.size === 0) return;
  // The copy has the same shape as the view, so the two are walked side by side.
  const from = document.createTreeWalker(element, NodeFilter.SHOW_ELEMENT);
  const to = document.createTreeWalker(copy, NodeFilter.SHOW_ELEMENT);
  let a: Node | null = from.currentNode;
  let b: Node | null = to.currentNode;
  while (a !== null && b !== null) {
    if (a instanceof Element && b instanceof HTMLElement && moving.has(a)) {
      const now = getComputedStyle(a);
      b.style.opacity = now.opacity;
      b.style.transform = now.transform;
      b.style.translate = now.translate;
      b.style.rotate = now.rotate;
      b.style.scale = now.scale;
    }
    a = from.nextNode();
    b = to.nextNode();
  }
}

/**
 * A still copy of `element` as it looks now, pinned where it stands; null where nothing
 * would be seen to leave (reduced motion, no animation, nothing laid out).
 */
function departureOf(element: HTMLElement): Departure | null {
  const parent = element.parentElement;
  if (parent === null || prefersReducedMotion() || !canAnimate()) return null;
  const rect = element.getBoundingClientRect();
  if (rect.width === 0 || rect.height === 0) return null;
  const copy = element.cloneNode(true) as HTMLElement;
  holdAsShown(element, copy);
  for (const node of copy.querySelectorAll('[id]')) node.removeAttribute('id');
  copy.className = styles['leaving'] ?? '';
  copy.setAttribute('aria-hidden', 'true');
  copy.inert = true;
  Object.assign(copy.style, {
    top: `${rect.top}px`,
    left: `${rect.left}px`,
    width: `${rect.width}px`,
    height: `${rect.height}px`,
    // It shrinks about the middle of the window, so what was being read stays where it was read.
    transformOrigin: `50% ${window.innerHeight / 2 - rect.top}px`,
  });
  return { copy, parent };
}

function depart({ copy, parent }: Departure): void {
  parent.append(copy);
  // Quicker than the view arriving, so the two are never read over each other.
  const fade = copy.animate(
    // From how the view looked as it went: it may itself have been fading in.
    [{ opacity: 0, transform: 'scale(0.98)' }],
    { duration: readDurationToken('--duration-quick', 150), easing: 'ease-out', fill: 'forwards' },
  );
  void fade.finished.then(
    () => copy.remove(),
    () => copy.remove(),
  );
}

/**
 * Holds one view of the Ask screen. When it goes, a still copy of it fades out
 * where it stood, while the view that replaces it is already in place, so the
 * page never jumps. Under reduced motion it simply goes.
 */
export function LeavesInPlace({
  arrives = false,
  children,
}: {
  /** True when it takes the place of a view that just went: it fades in as that one fades out. */
  arrives?: boolean;
  children: React.ReactNode;
}): React.ReactElement {
  const ref = React.useRef<HTMLDivElement>(null);
  const pending = React.useRef<object | null>(null);

  React.useLayoutEffect(() => {
    pending.current = null;
    const element = ref.current;
    return () => {
      const departure = element === null ? null : departureOf(element);
      if (departure === null) return;
      const token = {};
      pending.current = token;
      // Development mounts each view twice; one put straight back has not left.
      queueMicrotask(() => {
        if (pending.current === token) depart(departure);
      });
    };
  }, []);

  return (
    <div ref={ref} className={arrives ? styles['arriving'] : undefined}>
      {children}
    </div>
  );
}
