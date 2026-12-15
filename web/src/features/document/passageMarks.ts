/**
 * Where an answer's cited passages sit in a document's text, so the reading
 * view can mark them. A passage is matched ignoring case and how its
 * whitespace runs, since OCR line breaks rarely survive into a quote.
 */
import type { CitedPassage } from '../../api/ask';

/** One marked stretch of the text, `[start, end)` in the text's own offsets. */
export interface MarkRange {
  start: number;
  end: number;
}

export interface PassageMarks {
  /** The marks in reading order; passages that overlap share one mark. */
  marks: MarkRange[];
  /** The passages found nowhere in the text. */
  missing: CitedPassage[];
}

/** The OCR text's page markers: "--- Page 3 ---" or "--- Page 3 (model) ---". */
const PAGE_MARKER = /^--- Page (\d+)(?: \([^)]+\))? ---$\n?/gm;

interface PageMarker {
  start: number;
  end: number;
  page: number;
}

/** Where each page marker sits in the text. */
export function pageMarkers(text: string): PageMarker[] {
  return [...text.matchAll(PAGE_MARKER)].map((m) => ({
    start: m.index,
    end: m.index + m[0].length,
    page: Number(m[1]),
  }));
}

/**
 * The text folded for matching (lower case, each whitespace run one space,
 * none at the ends, page markers read as whitespace, since passages are cut
 * from text without them) with, for each folded code unit, the offset in the
 * original text it came from.
 */
function fold(text: string, markers: PageMarker[] = []): { folded: string; origin: number[] } {
  let folded = '';
  const origin: number[] = [];
  let pendingSpace = -1;
  let next = 0;
  for (let i = 0; i < text.length; i += 1) {
    const marker = markers[next];
    if (marker !== undefined && i === marker.start) {
      if (pendingSpace === -1 && folded !== '') pendingSpace = i;
      i = marker.end - 1;
      next += 1;
      continue;
    }
    const ch = text[i] as string;
    if (/\s/.test(ch)) {
      if (pendingSpace === -1 && folded !== '') pendingSpace = i;
      continue;
    }
    if (pendingSpace !== -1) {
      folded += ' ';
      origin.push(pendingSpace);
      pendingSpace = -1;
    }
    // Lower-casing can lengthen a character; each unit it yields maps back to it.
    for (const unit of ch.toLowerCase()) {
      folded += unit;
      for (let k = 0; k < unit.length; k += 1) origin.push(i);
    }
  }
  return { folded, origin };
}

/**
 * Find each passage in `text`, first on its cited page when it names one and
 * then anywhere, and merge the overlapping ones.
 */
export function findPassageMarks(text: string, passages: CitedPassage[]): PassageMarks {
  const markers = pageMarkers(text);
  const { folded, origin } = fold(text, markers);
  const found: MarkRange[] = [];
  const missing: CitedPassage[] = [];
  for (const passage of passages) {
    const needle = fold(passage.text).folded;
    const at = needle === '' ? -1 : locate(folded, origin, needle, markers, passage.page_hint);
    if (at === -1) {
      missing.push(passage);
      continue;
    }
    found.push({ start: origin[at] as number, end: (origin[at + needle.length - 1] as number) + 1 });
  }
  found.sort((a, b) => a.start - b.start);
  const marks: MarkRange[] = [];
  for (const range of found) {
    const last = marks[marks.length - 1];
    if (last !== undefined && range.start <= last.end) last.end = Math.max(last.end, range.end);
    else marks.push({ ...range });
  }
  return { marks, missing };
}

/** The first match at or after the cited page's marker, else the first anywhere. */
function locate(
  folded: string,
  origin: number[],
  needle: string,
  markers: PageMarker[],
  pageHint: number | null | undefined,
): number {
  const marker = pageHint == null ? undefined : markers.find((m) => m.page === pageHint);
  if (marker !== undefined) {
    const from = origin.findIndex((o) => o >= marker.start);
    const at = from === -1 ? -1 : folded.indexOf(needle, from);
    if (at !== -1) return at;
  }
  return folded.indexOf(needle);
}
