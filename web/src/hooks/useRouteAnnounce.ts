import { useEffect, useRef, type RefObject } from 'react';
import { useLocation, useNavigationType } from 'react-router-dom';

const SUFFIX = 'Paperless AI Search';

/** Page names match the nav labels; an unknown path keeps the document's own title. */
export function pageName(pathname: string): string | undefined {
  if (pathname === '/') return 'Ask';
  if (pathname === '/login') return 'Sign in';
  if (pathname === '/setup') return 'Set up';
  if (pathname === '/library') return 'Library';
  if (pathname === '/index') return 'Index';
  if (pathname === '/settings') return 'Overview';
  if (pathname === '/settings/paperless') return 'Paperless';
  if (pathname === '/settings/ai') return 'AI';
  if (pathname === '/settings/reading') return 'Reading scans';
  if (pathname === '/settings/sorting') return 'Sorting and tagging';
  if (pathname === '/settings/search') return 'Search and answers';
  if (pathname === '/settings/system') return 'System';
  if (pathname === '/settings/users') return 'Users';
  if (pathname === '/settings/keys') return 'API keys';
  if (pathname === '/settings/account') return 'Account';
  if (/^\/(library\/)?document\/[^/]+$/.test(pathname)) return 'Document';
  return undefined;
}

// Long enough for a slow API to finish loading and remount a page's layout.
const WATCH_MS = 10_000;

function focusQuietly(el: HTMLElement, preventScroll: boolean): void {
  if (!el.hasAttribute('tabindex')) el.setAttribute('tabindex', '-1');
  // Focus here is a reading position, not a control, so it gets no ring; a later Tab back keeps its normal one.
  const before = el.style.outline;
  el.style.outline = 'none';
  el.addEventListener('blur', () => { el.style.outline = before; }, { once: true });
  // Back and Forward leave the page where the browser or the screen puts it; a new page scrolls to its heading.
  if (preventScroll) el.focus({ preventScroll: true });
  else el.focus();
}

/**
 * Keeps `document.title` in step with the route and, when the pathname changes
 * after the first render, moves focus to the page heading (or `<main>`) so a
 * screen reader announces the new page. Pages with neither get `fallback`. A query-string change leaves focus alone.
 * Focus moves without scrolling on Back and Forward, so the page keeps the position it returns to.
 * `shownPathname` is the path of the screen on view, when that trails the URL during a transition.
 *
 * A heading that renders late, or is replaced after it took focus, is
 * focused when it appears. That wait ends after ten seconds, on the
 * first key or pointer press, once focus sits on something the hook did not put there,
 * or once the URL has moved to another page. Focus a screen gave one of its own
 * controls on arrival stays there.
 */
export function useRouteAnnounce(fallback: RefObject<HTMLElement | null>, shownPathname?: string): void {
  const urlPathname = useLocation().pathname;
  const pathname = shownPathname ?? urlPathname;
  const isBackOrForward = useRef(false);
  isBackOrForward.current = useNavigationType() === 'POP';
  const baseTitle = useRef(document.title);
  const previous = useRef(pathname);
  const url = useRef(urlPathname);
  url.current = urlPathname;
  // Read before the new screen commits, so focus it moves on arrival can be told from focus it found.
  const focusBefore = useRef<Element | null>(null);
  focusBefore.current = document.activeElement;

  useEffect(() => {
    const name = pageName(pathname);
    document.title = name === undefined ? baseTitle.current : `${name} · ${SUFFIX}`;

    if (previous.current === pathname) return;
    previous.current = pathname;

    const root = fallback.current ?? document.body;
    const active = document.activeElement;
    if (active !== null && active !== root && active !== focusBefore.current && root.contains(active)) return;

    const preventScroll = isBackOrForward.current;
    const startedAt = url.current;
    let focused: HTMLElement | null = null;
    const focusTarget = (): void => {
      const target = document.querySelector<HTMLElement>('h1') ?? document.querySelector<HTMLElement>('main') ?? fallback.current;
      if (target === null || target === document.activeElement) return;
      focusQuietly(target, preventScroll);
      focused = target;
    };
    focusTarget();

    const stop = (): void => {
      observer.disconnect();
      window.clearTimeout(timer);
      document.removeEventListener('keydown', stop, true);
      document.removeEventListener('pointerdown', stop, true);
    };
    const observer = new MutationObserver(() => {
      // A page Back or a link has already left would otherwise focus with that page's own scrolling.
      if (url.current !== startedAt) {
        stop();
        return;
      }
      const active = document.activeElement;
      if (active !== document.body && active !== fallback.current && active !== focused) {
        stop();
        return;
      }
      const heading = document.querySelector<HTMLElement>('h1');
      if (heading !== null && heading !== active) focusTarget();
    });
    // Suspense hides and reveals the wrapper's children with an inline style.
    observer.observe(root, { childList: true, subtree: true, attributes: true, attributeFilter: ['style'] });
    const timer = window.setTimeout(stop, WATCH_MS);
    document.addEventListener('keydown', stop, true);
    document.addEventListener('pointerdown', stop, true);
    return stop;
  }, [pathname, fallback]);
}
