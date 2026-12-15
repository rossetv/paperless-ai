/**
 * How an answer hands a cited document its passages: the link carries
 * `?cite=<n>` (the citation's number in the answer) and the navigation's
 * location state carries the passages the answer quoted from this document.
 */

import type { CitedPassage } from '../../api/ask';

/** Location state for a link from an answer to one of its sources. */
export interface DocumentLinkState {
  passages?: CitedPassage[];
  /** Set where the answer opens a document, so its back link may step back to the answer. */
  openedFromAnswer?: true;
}

function toPassage(value: unknown): CitedPassage | null {
  if (typeof value === 'string') return value.trim() === '' ? null : { text: value };
  if (typeof value !== 'object' || value === null) return null;
  const { text, page_hint: pageHint } = value as { text?: unknown; page_hint?: unknown };
  if (typeof text !== 'string' || text.trim() === '') return null;
  return typeof pageHint === 'number' && Number.isInteger(pageHint) && pageHint > 0
    ? { text, page_hint: pageHint }
    : { text };
}

/**
 * The cited passages in a location state, as strings or `{text, page_hint}`.
 * Anything else yields none: history state outlives the code that wrote it.
 */
export function readCitedPassages(state: unknown): CitedPassage[] {
  if (typeof state !== 'object' || state === null) return [];
  const { passages } = state as { passages?: unknown };
  if (!Array.isArray(passages)) return [];
  return passages.map(toPassage).filter((p): p is CitedPassage => p !== null);
}

/** The citation number in `?cite=`, or null when it is missing or not a positive integer. */
export function readCite(params: URLSearchParams): number | null {
  const raw = params.get('cite');
  if (raw === null || !/^\d+$/.test(raw)) return null;
  const n = Number(raw);
  return n > 0 ? n : null;
}

/** The parent screen's query string: the document's own `cite` does not belong to it. */
export function parentSearchOf(params: URLSearchParams): string {
  const kept = new URLSearchParams(params);
  kept.delete('cite');
  const s = kept.toString();
  return s === '' ? '' : `?${s}`;
}

/** Words of a passage the viewer searches for; a whole passage seldom survives a PDF's line breaks. */
const SEARCH_WORDS = 8;

/**
 * Open parameters for the browser's PDF viewer: fit the page to the sheet's
 * width, start at the first passage's page, and, where the viewer supports it,
 * find and mark the passage's opening words.
 */
export function pdfViewerFragment(passages: CitedPassage[]): string {
  const parts = ['toolbar=0', 'navpanes=0'];
  const first = passages[0];
  if (first?.page_hint != null) parts.push(`page=${first.page_hint}`);
  parts.push('view=FitH');
  if (first !== undefined) {
    const words = first.text.trim().split(/\s+/).slice(0, SEARCH_WORDS).join(' ');
    parts.push(`search=${encodeURIComponent(words)}`, 'phrase=true');
  }
  return `#${parts.join('&')}`;
}
