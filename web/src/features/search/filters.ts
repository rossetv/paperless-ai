import type { FilterRequest } from '../../api/types';

/** True when at least one filter value is set on the request. */
export function hasActiveFilters(filters: FilterRequest): boolean {
  return (
    filters.tag_ids.length > 0 ||
    filters.correspondent_id != null ||
    filters.document_type_id != null ||
    filters.date_from != null ||
    filters.date_to != null
  );
}

const MONTHS = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
] as const;

interface Day {
  day: number;
  month: number;
  year: number;
}

/** A `YYYY-MM-DD` date read from its digits, so no time zone can move it; null when it is no real day. */
function readDay(iso: string): Day | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (match === null) return null;
  const [year, month, day] = [Number(match[1]), Number(match[2]) - 1, Number(match[3])];
  if (month < 0 || month > 11 || day < 1 || day > lastDay(year, month)) return null;
  return { day, month, year };
}

function lastDay(year: number, month: number): number {
  return new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
}

const inWords = (d: Day): string => `${d.day} ${MONTHS[d.month]} ${d.year}`;

const dayNumber = (d: Day): number => (d.year * 12 + d.month) * 31 + d.day;

/**
 * The dates a question was limited to, in words: "March 2026", "1–15 March 2026",
 * "since 1 March 2026", "until 31 March 2026"; null when it was not limited by date.
 */
export function datesLabel(from: string | null | undefined, to: string | null | undefined): string | null {
  const hasFrom = from != null && from !== '';
  const hasTo = to != null && to !== '';
  const start = hasFrom ? readDay(from) : null;
  const end = hasTo ? readDay(to) : null;
  const say = (iso: string, day: Day | null): string => (day === null ? iso : inWords(day));
  if (hasFrom && hasTo) {
    if (start === null || end === null) return `${say(from, start)} – ${say(to, end)}`;
    if (dayNumber(start) > dayNumber(end)) return datesLabel(to, from);
    const sameYear = start.year === end.year;
    const sameMonth = sameYear && start.month === end.month;
    if (sameMonth && start.day === end.day) return inWords(start);
    if (start.day === 1 && end.day === lastDay(end.year, end.month)) {
      if (sameMonth) return `${MONTHS[start.month]} ${start.year}`;
      if (sameYear && start.month === 0 && end.month === 11) return String(start.year);
    }
    if (sameMonth) return `${start.day}–${end.day} ${MONTHS[start.month]} ${start.year}`;
    if (sameYear) return `${start.day} ${MONTHS[start.month]} – ${inWords(end)}`;
    return `${inWords(start)} – ${inWords(end)}`;
  }
  if (hasFrom) return `since ${say(from, start)}`;
  if (hasTo) return `until ${say(to, end)}`;
  return null;
}
