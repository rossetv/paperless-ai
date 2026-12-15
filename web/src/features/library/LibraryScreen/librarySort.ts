import type { LibraryDocument } from '../../../api/types';

/** What the list is ordered by. `sender` and `type` are the API's names for correspondent and document type. */
export type SortKey = 'created' | 'title' | 'sender' | 'type';

export interface SortChoice {
  id: string;
  sort: SortKey;
  descending: boolean;
  label: string;
}

/** Each key in both directions, so the direction is plain in the menu rather than a second control. */
export const SORT_CHOICES: ReadonlyArray<SortChoice> = [
  { id: 'created-desc', sort: 'created', descending: true, label: 'Newest' },
  { id: 'created-asc', sort: 'created', descending: false, label: 'Oldest' },
  { id: 'title-asc', sort: 'title', descending: false, label: 'Title A to Z' },
  { id: 'title-desc', sort: 'title', descending: true, label: 'Title Z to A' },
  { id: 'sender-asc', sort: 'sender', descending: false, label: 'Sender A to Z' },
  { id: 'sender-desc', sort: 'sender', descending: true, label: 'Sender Z to A' },
  { id: 'type-asc', sort: 'type', descending: false, label: 'Type A to Z' },
  { id: 'type-desc', sort: 'type', descending: true, label: 'Type Z to A' },
];

export const DEFAULT_SORT: SortKey = 'created';

/** Dates read newest first; every other key reads from A. */
export function defaultDescending(sort: SortKey): boolean {
  return sort === 'created';
}

export function choiceFor(sort: SortKey, descending: boolean): SortChoice {
  return SORT_CHOICES.find((c) => c.sort === sort && c.descending === descending) ?? SORT_CHOICES[0]!;
}

const MONTHS = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
];

export interface LedgerGroup {
  key: string;
  /** The gutter label; null when the order has no natural grouping (title). */
  label: string | null;
  /** A quieter second line under the label, such as the year. */
  sub: string | null;
  documents: LibraryDocument[];
}

interface Heading {
  key: string;
  label: string;
  sub: string | null;
}

function headingFor(doc: LibraryDocument, sort: SortKey): Heading | null {
  if (sort === 'sender') {
    const name = doc.correspondent ?? 'Unknown sender';
    return { key: name, label: name, sub: null };
  }
  if (sort === 'type') {
    const name = doc.document_type ?? 'No type';
    return { key: name, label: name, sub: null };
  }
  if (sort === 'created') {
    const match = /^(\d{4})-(\d{2})/.exec(doc.created ?? '');
    const month = match === null ? undefined : MONTHS[Number(match[2]) - 1];
    if (match === null || month === undefined) return { key: 'none', label: 'No date', sub: null };
    return { key: `${match[1]}-${match[2]}`, label: month, sub: match[1]! };
  }
  return null;
}

/**
 * Runs of neighbours under one heading. A list sorted by `sort` never repeats a heading,
 * but a list in another order can, and a repeat still gets a key of its own.
 */
export function groupDocuments(documents: LibraryDocument[], sort: SortKey): LedgerGroup[] {
  const groups: LedgerGroup[] = [];
  const seen = new Map<string, number>();
  let lastHeading: string | undefined;
  for (const doc of documents) {
    const heading = headingFor(doc, sort);
    const headingKey = heading?.key ?? 'all';
    const last = groups[groups.length - 1];
    if (last !== undefined && lastHeading === headingKey) {
      last.documents.push(doc);
      continue;
    }
    const times = seen.get(headingKey) ?? 0;
    seen.set(headingKey, times + 1);
    const key = times === 0 ? headingKey : `${headingKey}#${times}`;
    groups.push({ key, label: heading?.label ?? null, sub: heading?.sub ?? null, documents: [doc] });
    lastHeading = headingKey;
  }
  return groups;
}
