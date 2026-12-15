import React, { startTransition, useEffect, useLayoutEffect, useMemo, useRef, useState, type Ref } from 'react';
import { useLocation, useNavigationType, type Location } from 'react-router-dom';
import { canAnimate, playExit, prefersReducedMotion, readDurationToken } from '../../../lib/motion';
import { screenOf, slideDirection } from '../screens';
import styles from './ScreenTransition.module.css';

/** How far a screen slides in when the nav switches tabs. */
const SLIDE_PX = 20;
/** Under reduced motion a screen only fades, and quickly. */
const REDUCED_MAX_MS = 200;
/** How long Back waits for a screen still loading to grow tall enough to return to its place. */
const RESTORE_WAIT_MS = 5000;
/** Input that means the person has started scrolling themselves. */
const OWN_SCROLL_EVENTS = ['wheel', 'touchstart', 'keydown', 'pointerdown'] as const;

/**
 * Scrolls to `y`, and while the page is still too short for it (a list loading late), again each
 * time the screen grows, until it gets there, the person scrolls, or the wait runs out.
 * Returns a function that stops waiting.
 */
function restoreScroll(screen: HTMLElement, y: number): () => void {
  window.scrollTo(0, y);
  if (window.scrollY >= y - 1 || typeof ResizeObserver === 'undefined') return () => undefined;
  const observer = new ResizeObserver(() => {
    window.scrollTo(0, y);
    if (window.scrollY >= y - 1) stop();
  });
  const timer = window.setTimeout(stop, RESTORE_WAIT_MS);
  function stop(): void {
    observer.disconnect();
    window.clearTimeout(timer);
    OWN_SCROLL_EVENTS.forEach((type) => window.removeEventListener(type, stop));
  }
  observer.observe(screen);
  OWN_SCROLL_EVENTS.forEach((type) => window.addEventListener(type, stop, { passive: true }));
  return stop;
}

interface View {
  location: Location;
  /** How the shown screen comes in: a slide direction, 0 for a plain fade, null for not at all. */
  enter: number | null;
}

function readEasing(name: string, fallback: string): string {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value === '' ? fallback : value;
}

function playEnter(element: HTMLElement, direction: number): void {
  const reduced = prefersReducedMotion();
  const duration = readDurationToken('--duration-standard', 240);
  element.animate([{ opacity: 0 }, { opacity: 1 }], {
    duration: reduced ? Math.min(duration, REDUCED_MAX_MS) : duration,
    easing: readEasing('--easing-out', 'ease-out'),
  });
  // `left`, not a transform: a transform would carry the screen's fixed bars along with it.
  if (!reduced && direction !== 0) {
    element.animate([{ left: `${direction * SLIDE_PX}px` }, { left: '0px' }], {
      duration: readDurationToken('--duration-sheet', 350),
      easing: readEasing('--easing-spring', 'ease-out'),
    });
  }
}

export interface ScreenTransitionProps {
  /** Renders the screen for the location being shown, which trails the URL while the old screen leaves. */
  children: (location: Location) => React.ReactNode;
  ref?: Ref<HTMLDivElement>;
}

/**
 * Moves between screens one at a time: the old screen fades out, then the new
 * one fades in, sliding the way the nav moved when it was a tab switch. Never
 * are two screens on view at once. A path on the same screen swaps at once and
 * fades in; a change to the query string alone swaps with no motion at all.
 */
export function ScreenTransition({ children, ref }: ScreenTransitionProps): React.ReactElement {
  const location = useLocation();
  const navigationType = useNavigationType();
  const [view, setView] = useState<View>({ location, enter: null });
  const [leaving, setLeaving] = useState(false);
  const element = useRef<HTMLDivElement | null>(null);
  const latest = useRef({ location, navigationType });
  /** The key of the screen on view, and the scroll each key was left at. */
  const placed = useRef(view.location.key);
  const scrolls = useRef(new Map<string, number>());
  const stopRestoring = useRef<() => void>(() => undefined);

  useLayoutEffect(() => {
    latest.current = { location, navigationType };
  });

  const shown = view.location;
  // The screen on view renders once per location shown, not on each URL change behind it: a redirect
  // on a leaving screen would otherwise navigate again on every render until the fade ends.
  const screen = useMemo(() => children(shown), [children, shown]);
  if (!leaving && location.key !== shown.key) {
    if (screenOf(location.pathname) === screenOf(shown.pathname)) {
      setView({ location, enter: location.pathname === shown.pathname ? null : 0 });
    } else if (canAnimate()) {
      setLeaving(true);
    } else {
      setView({ location, enter: null });
    }
  }

  useEffect(() => {
    if (!leaving) return undefined;
    const controller = new AbortController();
    void playExit(element.current, [{ opacity: 1 }, { opacity: 0 }], controller.signal).then(() => {
      if (controller.signal.aborted) return;
      const next = latest.current;
      // As a transition, a page still loading keeps the faded screen in place rather than flashing a loader.
      startTransition(() => {
        setView((before) => ({
          location: next.location,
          enter: slideDirection(before.location.pathname, next.location.pathname),
        }));
        setLeaving(false);
      });
    });
    return () => controller.abort();
  }, [leaving]);

  // The browser would restore scroll while the old, shorter screen is still on view and be cut short.
  useEffect(() => {
    const before = history.scrollRestoration;
    history.scrollRestoration = 'manual';
    const remember = (): void => {
      scrolls.current.set(placed.current, window.scrollY);
    };
    window.addEventListener('scroll', remember, { passive: true });
    return () => {
      stopRestoring.current();
      history.scrollRestoration = before;
      window.removeEventListener('scroll', remember);
    };
  }, []);

  useLayoutEffect(() => {
    const el = element.current;
    if (el === null) return;
    const key = view.location.key;
    if (key !== placed.current) {
      placed.current = key;
      stopRestoring.current();
      // Back returns to the place the screen was left at; a new screen starts at its top.
      if (latest.current.navigationType === 'POP') stopRestoring.current = restoreScroll(el, scrolls.current.get(key) ?? 0);
      else if (view.enter !== null) window.scrollTo(0, 0);
    }
    if (!canAnimate()) return;
    el.getAnimations().forEach((animation) => animation.cancel());
    if (view.enter !== null) playEnter(el, view.enter);
  }, [view]);

  const setRef = (node: HTMLDivElement | null): void => {
    element.current = node;
    if (typeof ref === 'function') ref(node);
    else if (ref) ref.current = node;
  };

  return (
    <div ref={setRef} tabIndex={-1} className={styles['screen']} data-leaving={leaving || undefined}>
      {screen}
    </div>
  );
}
