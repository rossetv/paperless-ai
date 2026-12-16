import React from 'react';
import { canAnimate, prefersReducedMotion, readDurationToken } from '../../../lib/motion';
import styles from './AskScreen.module.css';

/** How an element caught mid-entrance looks at one moment. */
interface Look {
  opacity: string;
  transform: string;
  translate: string;
  rotate: string;
  scale: string;
}

/** A view as it went: where it stood and how each element caught mid-entrance looked, by its place in the view. */
interface Departure {
  view: HTMLElement;
  parent: HTMLElement;
  rect: DOMRect;
  looks: Map<number, Look>;
}

function elementsOf(root: HTMLElement): Element[] {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
  const found: Element[] = [];
  for (let node: Node | null = walker.currentNode; node !== null; node = walker.nextNode()) found.push(node as Element);
  return found;
}

/** The look of each element of `view` that is caught mid-entrance, since a copy's own entrances do not play. */
function looksOf(view: HTMLElement): Map<number, Look> {
  const looks = new Map<number, Look>();
  if (typeof view.getAnimations !== 'function') return looks;
  const moving = new Set<Element>();
  for (const animation of view.getAnimations({ subtree: true })) {
    const target = animation.effect instanceof KeyframeEffect ? animation.effect.target : null;
    if (target !== null) moving.add(target);
  }
  if (moving.size === 0) return looks;
  elementsOf(view).forEach((element, index) => {
    if (!moving.has(element)) return;
    const now = getComputedStyle(element);
    looks.set(index, { opacity: now.opacity, transform: now.transform, translate: now.translate, rotate: now.rotate, scale: now.scale });
  });
  return looks;
}

/**
 * What a copy of `view` needs, read while it is still on screen; null where nothing would be seen
 * to leave (reduced motion, no animation, nothing laid out).
 */
function departureOf(view: HTMLElement): Departure | null {
  const parent = view.parentElement;
  if (parent === null || prefersReducedMotion() || !canAnimate()) return null;
  const rect = view.getBoundingClientRect();
  if (rect.width === 0 || rect.height === 0) return null;
  return { view, parent, rect, looks: looksOf(view) };
}

/** Fades a still copy of the view that went where it stood, once it is known the screen stays. */
function depart({ view, parent, rect, looks }: Departure): void {
  // The whole screen went, not just this view: there is nothing to fade over.
  if (!parent.isConnected) return;
  const copy = view.cloneNode(true) as HTMLElement;
  elementsOf(copy).forEach((element, index) => {
    const look = looks.get(index);
    if (look !== undefined && element instanceof HTMLElement) Object.assign(element.style, look);
  });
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
  parent.append(copy);
  // Quicker than the view arriving, which waits for it, so the two are never read over each other.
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
