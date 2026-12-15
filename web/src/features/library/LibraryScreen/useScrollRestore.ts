import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useLocation, useNavigationType } from 'react-router-dom';

/** Where the list was scrolled to, per history entry, for the way back from a document. */
const scrollKey = (locationKey: string): string => `library-scroll:${locationKey}`;

// Only the first screen of a page load can be a fresh visit or a reload; later ones are in-app.
let firstScreenOfLoad = true;

/**
 * How the page was loaded (navigate, reload, back_forward) when this is the first screen of
 * that load, else null. A load on another screen, then Back to this one, is in-app.
 */
function pageLoadType(): string | null {
  const first = firstScreenOfLoad;
  firstScreenOfLoad = false;
  if (!first) return null;
  const [nav] = performance.getEntriesByType('navigation') as PerformanceNavigationTiming[];
  if (!nav || new URL(nav.name).pathname !== window.location.pathname) return null;
  return nav.type;
}

/**
 * Remembers the scroll position when a document is opened and puts it back once the list has
 * rendered on the way back. A fresh visit or a reload starts at the top. Returns the function to
 * call just before leaving for a document.
 */
export function useScrollRestore(ready: boolean): () => void {
  const location = useLocation();
  const navigationType = useNavigationType();
  const [isReturn] = useState(() => {
    const loadType = pageLoadType();
    return navigationType === 'POP' && (loadType === null || loadType === 'back_forward');
  });

  // The browser restores scroll before an uncached list has loaded, when the page is still
  // short, so it lands near the top. The entry is kept so the next Back to it restores again.
  const restored = useRef(false);
  useLayoutEffect(() => {
    if (restored.current || !ready) return;
    restored.current = true;
    if (!isReturn) return;
    try {
      const saved = Number(sessionStorage.getItem(scrollKey(location.key)));
      if (saved > 0) window.scrollTo({ top: saved, behavior: 'instant' });
    } catch {
      // Storage can be blocked; the browser's own restore is then all there is.
    }
  }, [ready, location.key, isReturn]);

  // Every page load's first entry is "default", so a position saved for an earlier load
  // would otherwise come back on a later reload.
  const [mountKey] = useState(location.key);
  useEffect(() => {
    if (isReturn) return;
    try {
      sessionStorage.removeItem(scrollKey(mountKey));
    } catch {
      // Storage can be blocked; there is then nothing saved to drop.
    }
  }, [isReturn, mountKey]);

  return useCallback(() => {
    try {
      sessionStorage.setItem(scrollKey(location.key), String(window.scrollY));
    } catch {
      // Storage can be blocked; Back then relies on the browser's own restore.
    }
  }, [location.key]);
}
