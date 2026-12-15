import { useEffect, useRef, useState, type RefObject } from 'react';

/** Below this width the app is laid out for a phone: menus become sheets, the nav sits at the bottom. */
export const PHONE_QUERY = '(width < 700px)';

const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)';

/** Whether `query` matches now; false where matchMedia is missing (tests, old browsers). */
export function matchesMedia(query: string): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(query).matches;
}

export function isPhoneViewport(): boolean {
  return matchesMedia(PHONE_QUERY);
}

export function prefersReducedMotion(): boolean {
  return matchesMedia(REDUCED_MOTION_QUERY);
}

/** Whether exits can be animated at all; without the Web Animations API they are skipped. */
export function canAnimate(): boolean {
  return typeof Element !== 'undefined' && typeof Element.prototype.animate === 'function';
}

const EXIT_FALLBACK_MS = 160;

/** Reads a duration token such as `--duration-exit` in milliseconds, so CSS stays the one source. */
export function readDurationToken(name: string, fallbackMs: number): number {
  if (typeof document === 'undefined') return fallbackMs;
  const raw = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const match = /^(\d+(?:\.\d+)?)(ms|s)$/.exec(raw);
  if (!match) return fallbackMs;
  const value = Number(match[1]);
  return match[2] === 's' ? value * 1000 : value;
}

/**
 * Plays an exit on `element` and resolves when it is done. Under reduced motion
 * only the opacity of the keyframes is kept. Resolves at once when nothing can
 * be animated, and early when `signal` aborts (the animation is cancelled).
 */
export function playExit(
  element: Element | null,
  keyframes: Keyframe[],
  signal?: AbortSignal,
  durationToken = '--duration-exit',
): Promise<void> {
  if (!element || !canAnimate() || signal?.aborted) return Promise.resolve();
  const frames = prefersReducedMotion()
    ? keyframes.map((frame) => ({ opacity: frame['opacity'] ?? 1 }))
    : keyframes;
  const animation = element.animate(frames, {
    duration: readDurationToken(durationToken, EXIT_FALLBACK_MS),
    easing: 'cubic-bezier(0.4, 0, 0.9, 0.5)',
    fill: 'forwards',
  });
  signal?.addEventListener('abort', () => animation.cancel(), { once: true });
  return animation.finished.then(
    () => undefined,
    () => undefined,
  );
}

export interface Presence<T extends HTMLElement> {
  /** Render the element while this is true: it stays true through the exit. */
  present: boolean;
  /** True while the exit plays; the element should ignore input then. */
  leaving: boolean;
  /** Attach to the element the exit animates. */
  ref: RefObject<T | null>;
}

/**
 * Keeps an element mounted after `open` turns false, long enough for `exit`
 * to play on it. Where nothing can animate the element unmounts at once.
 * Reopening during the exit cancels it.
 */
export function usePresence<T extends HTMLElement>(
  open: boolean,
  exit: (element: T, signal: AbortSignal) => Promise<void>,
): Presence<T> {
  const ref = useRef<T>(null);
  const [wasOpen, setWasOpen] = useState(open);
  const [leaving, setLeaving] = useState(false);
  const exitRef = useRef(exit);
  useEffect(() => {
    exitRef.current = exit;
  }, [exit]);

  if (open !== wasOpen) {
    setWasOpen(open);
    setLeaving(!open && canAnimate());
  }

  useEffect(() => {
    if (!leaving) return undefined;
    const controller = new AbortController();
    const element = ref.current;
    const done = element ? exitRef.current(element, controller.signal) : Promise.resolve();
    void done.then(() => {
      if (!controller.signal.aborted) setLeaving(false);
    });
    return () => controller.abort();
  }, [leaving]);

  return { present: open || leaving, leaving, ref };
}
