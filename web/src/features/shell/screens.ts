import type { IconName } from '../../components/primitives/Icon/Icon';

export type Tab = 'ask' | 'library' | 'settings' | 'index';

export interface TabLink {
  tab: Tab;
  to: string;
  label: string;
  icon: IconName;
}

const ASK: TabLink = { tab: 'ask', to: '/', label: 'Ask', icon: 'ask' };
const LIBRARY: TabLink = { tab: 'library', to: '/library', label: 'Library', icon: 'library' };
const SETTINGS: TabLink = { tab: 'settings', to: '/settings', label: 'Settings', icon: 'admin' };
const INDEX: TabLink = { tab: 'index', to: '/index', label: 'Index', icon: 'index' };

/** The nav's tabs. Admins reach the index from Settings; everyone else has it as a tab of its own. */
export function tabLinks(isAdmin: boolean): TabLink[] {
  return [ASK, LIBRARY, isAdmin ? SETTINGS : INDEX];
}

export function isDocumentPath(pathname: string): boolean {
  return /^\/(library\/)?document\/[^/]+\/?$/.test(pathname);
}

/**
 * The tab a path belongs to: a document opened from an answer is still under Ask, and one
 * linked to with no question is under Library, where its bar leads back to.
 */
export function tabFor(pathname: string, isAdmin: boolean, search = ''): Tab | null {
  if (pathname.startsWith('/document/')) return new URLSearchParams(search).has('q') ? 'ask' : 'library';
  if (pathname === '/') return 'ask';
  if (pathname === '/library' || pathname.startsWith('/library/')) return 'library';
  if (pathname === '/index') return isAdmin ? 'settings' : 'index';
  if (pathname === '/settings' || pathname.startsWith('/settings/')) return isAdmin ? 'settings' : null;
  return null;
}

/** Screens in the nav's order, so a switch slides the way the highlight moves. */
const SCREEN_ORDER = ['ask', 'library', 'settings'];

/**
 * The screen a path shows. Paths on one screen swap without the screen
 * leaving (the settings pages, a filter in the URL); a new screen replaces the old one.
 */
export function screenOf(pathname: string): string {
  if (pathname === '/') return 'ask';
  if (pathname === '/library') return 'library';
  if (pathname === '/index' || pathname === '/settings' || pathname.startsWith('/settings/')) return 'settings';
  return pathname;
}

/**
 * On a phone, Settings is a list whose rows push their pages: 1 for opening a page from the list,
 * -1 for going back to it, 0 for any other move.
 */
export function settingsPush(from: string, to: string): number {
  if (screenOf(from) !== 'settings' || screenOf(to) !== 'settings' || from === to) return 0;
  if (from === '/settings') return 1;
  return to === '/settings' ? -1 : 0;
}

/** -1 or 1 for a switch between two tabs, by their order in the nav; 0 for anything else. */
export function slideDirection(from: string, to: string): number {
  const a = SCREEN_ORDER.indexOf(screenOf(from));
  const b = SCREEN_ORDER.indexOf(screenOf(to));
  if (a < 0 || b < 0 || a === b) return 0;
  return b > a ? 1 : -1;
}

/** How strongly the background glows: most on the empty Ask screen, least behind a document. */
export function glowFor(pathname: string, search: string): number {
  if (isDocumentPath(pathname)) return 0.3;
  if (pathname === '/') return new URLSearchParams(search).has('q') ? 0.5 : 1;
  if (pathname === '/login' || pathname === '/setup') return 1;
  return 0.36;
}
