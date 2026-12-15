import { describe, it, expect } from 'vitest';
import { parseSearchParams } from './parseSearchParams';

describe('parseSearchParams', () => {
  it('puts dates given the wrong way round in order', () => {
    const { filters } = parseSearchParams('?q=total&from=2026-05-01&to=2026-01-01');
    expect(filters.date_from).toBe('2026-01-01');
    expect(filters.date_to).toBe('2026-05-01');
  });

  it('drops a date that is not a calendar date', () => {
    const { filters } = parseSearchParams('?from=yesterday&to=2026-01-01');
    expect(filters.date_from).toBeNull();
    expect(filters.date_to).toBe('2026-01-01');
  });
});
