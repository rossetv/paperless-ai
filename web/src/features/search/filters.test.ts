import { datesLabel, hasActiveFilters } from './filters';
import type { FilterRequest } from '../../api/types';

const EMPTY: FilterRequest = {
  tag_ids: [],
  correspondent_id: null,
  document_type_id: null,
  date_from: null,
  date_to: null,
};

describe('hasActiveFilters', () => {
  it('returns false when all filters are empty', () => {
    expect(hasActiveFilters(EMPTY)).toBe(false);
  });

  it('returns true when tag_ids is non-empty', () => {
    expect(hasActiveFilters({ ...EMPTY, tag_ids: [1] })).toBe(true);
  });

  it('returns true when correspondent_id is set', () => {
    expect(hasActiveFilters({ ...EMPTY, correspondent_id: 42 })).toBe(true);
  });

  it('returns true when document_type_id is set', () => {
    expect(hasActiveFilters({ ...EMPTY, document_type_id: 7 })).toBe(true);
  });

  it('returns true when date_from is set', () => {
    expect(hasActiveFilters({ ...EMPTY, date_from: '2024-01-01' })).toBe(true);
  });

  it('returns true when date_to is set', () => {
    expect(hasActiveFilters({ ...EMPTY, date_to: '2024-12-31' })).toBe(true);
  });

  it('returns true when multiple filters are set', () => {
    expect(
      hasActiveFilters({
        tag_ids: [1, 2],
        correspondent_id: 5,
        document_type_id: null,
        date_from: '2023-01-01',
        date_to: null,
      }),
    ).toBe(true);
  });
});

describe('datesLabel', () => {
  it('names a whole month by its name', () => {
    expect(datesLabel('2026-03-01', '2026-03-31')).toBe('March 2026');
    expect(datesLabel('2024-02-01', '2024-02-29')).toBe('February 2024');
  });

  it('names a whole year by its number', () => {
    expect(datesLabel('2025-01-01', '2025-12-31')).toBe('2025');
  });

  it('gives a range in words, saying the month and year once where they are shared', () => {
    expect(datesLabel('2026-03-01', '2026-03-15')).toBe('1–15 March 2026');
    expect(datesLabel('2026-03-10', '2026-04-15')).toBe('10 March – 15 April 2026');
    expect(datesLabel('2025-12-20', '2026-01-05')).toBe('20 December 2025 – 5 January 2026');
    expect(datesLabel('2026-03-04', '2026-03-04')).toBe('4 March 2026');
  });

  it('says since or until for an open range', () => {
    expect(datesLabel('2026-03-01', null)).toBe('since 1 March 2026');
    expect(datesLabel(null, '2026-03-31')).toBe('until 31 March 2026');
    expect(datesLabel('', '')).toBeNull();
  });

  it('puts a range given backwards in order', () => {
    expect(datesLabel('2026-03-31', '2026-03-01')).toBe('March 2026');
    expect(datesLabel('2026-03-15', '2026-03-01')).toBe('1–15 March 2026');
    expect(datesLabel('2026-01-05', '2025-12-20')).toBe('20 December 2025 – 5 January 2026');
  });

  it('keeps a date it cannot read as it was given', () => {
    expect(datesLabel('2026-13-01', null)).toBe('since 2026-13-01');
  });
});
