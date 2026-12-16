import { naturalUnit, unitRange } from './duration';

describe('naturalUnit', () => {
  it('shows a value in the largest offered unit it is a whole number of', () => {
    expect(naturalUnit(604_800, ['hours', 'days'])).toBe('days');
    expect(naturalUnit(180, ['seconds', 'minutes'])).toBe('minutes');
    expect(naturalUnit(90, ['seconds', 'minutes'])).toBe('seconds');
  });

  it('falls back to a unit not offered rather than round a value', () => {
    expect(naturalUnit(5400, ['hours', 'days'])).toBe('minutes');
    expect(naturalUnit(61, ['minutes', 'hours', 'days'])).toBe('seconds');
  });
});

describe('unitRange', () => {
  it('keeps only whole units inside the range in seconds', () => {
    expect(unitRange('days', 1, 315_360_000)).toEqual({ min: 1, max: 3650 });
    expect(unitRange('minutes', 1, 3600)).toEqual({ min: 1, max: 60 });
    expect(unitRange('days', 1, 3600)).toEqual({ min: 1, max: 0 });
  });
});
