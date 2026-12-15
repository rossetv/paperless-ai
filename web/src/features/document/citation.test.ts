import { describe, it, expect } from 'vitest';
import { pdfViewerFragment, readCite, readCitedPassages } from './citation';

describe('readCitedPassages', () => {
  it('takes passages given as text or as text with a page', () => {
    expect(readCitedPassages({ passages: ['Paid in full', { text: 'Due 3 March', page_hint: 2 }] })).toEqual([
      { text: 'Paid in full' },
      { text: 'Due 3 March', page_hint: 2 },
    ]);
  });

  it('ignores a state written by something else', () => {
    expect(readCitedPassages({ returnToResults: true })).toEqual([]);
    expect(readCitedPassages({ passages: 'Paid in full' })).toEqual([]);
    expect(readCitedPassages({ passages: [null, 7, { text: '  ' }, { text: 'Kept', page_hint: 'two' }] })).toEqual([
      { text: 'Kept' },
    ]);
  });
});

describe('readCite', () => {
  it('reads a positive citation number and nothing else', () => {
    expect(readCite(new URLSearchParams('cite=3'))).toBe(3);
    expect(readCite(new URLSearchParams('cite=0'))).toBeNull();
    expect(readCite(new URLSearchParams('cite=2x'))).toBeNull();
  });
});

describe('pdfViewerFragment', () => {
  it('searches for the opening words of the first passage, safely encoded', () => {
    const fragment = pdfViewerFragment([{ text: 'Rent & charges: one two three four five six seven' }]);
    expect(fragment).toContain(`search=${encodeURIComponent('Rent & charges: one two three four five')}`);
    expect(fragment).not.toContain('page=');
  });
});
