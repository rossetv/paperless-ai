import { describe, it, expect } from 'vitest';
import { findPassageMarks } from './passageMarks';

const marked = (text: string, passages: string[]): string[] =>
  findPassageMarks(
    text,
    passages.map((p) => ({ text: p })),
  ).marks.map((m) => text.slice(m.start, m.end));

describe('findPassageMarks', () => {
  it('matches a passage across the text’s own line breaks and case', () => {
    const text = 'Dear Alex,\n\nYour policy   renews on\n3 January 2027. Thank you.';
    expect(marked(text, ['your policy renews on 3 JANUARY 2027.'])).toEqual([
      'Your policy   renews on\n3 January 2027.',
    ]);
  });

  it('lists the passages not in the text as missing and marks the rest', () => {
    const result = findPassageMarks('Total to pay: £86.12', [
      { text: 'Total to pay: £86.12' },
      { text: 'Annual premium £548.10', page_hint: 2 },
    ]);
    expect(result.marks).toEqual([{ start: 0, end: 20 }]);
    expect(result.missing).toEqual([{ text: 'Annual premium £548.10', page_hint: 2 }]);
  });

  it('returns the marks in reading order whatever order the passages came in', () => {
    const text = 'First fact here. Middle. Second fact here.';
    expect(marked(text, ['Second fact here.', 'First fact here.'])).toEqual(['First fact here.', 'Second fact here.']);
  });

  it('merges passages that overlap into one mark', () => {
    const text = 'one two three four five';
    expect(marked(text, ['two three', 'three four'])).toEqual(['two three four']);
  });

  it('treats a blank passage as missing rather than matching everywhere', () => {
    expect(findPassageMarks('anything', [{ text: '  \n ' }]).marks).toEqual([]);
  });

  it('keeps offsets right after a character that lower-cases to two', () => {
    const text = 'İstanbul office. The deposit is £500.';
    expect(marked(text, ['the deposit is £500.'])).toEqual(['The deposit is £500.']);
  });
});

describe('findPassageMarks across pages', () => {
  it('marks a passage that runs over a page break, without the break’s marker line', () => {
    const text = '--- Page 1 ---\nThe tenancy ends on\n--- Page 2 (ocr) ---\n30 June 2027 at noon.';
    const result = findPassageMarks(text, [{ text: 'The tenancy ends on 30 June 2027' }]);
    expect(result.missing).toEqual([]);
    expect(result.marks.map((m) => text.slice(m.start, m.end))).toEqual([
      'The tenancy ends on\n--- Page 2 (ocr) ---\n30 June 2027',
    ]);
  });

  it('prefers the occurrence on the cited page over an earlier one', () => {
    const text = '--- Page 1 ---\nAcme Lettings Ltd\nIntro.\n--- Page 2 ---\nAcme Lettings Ltd\nDetails.';
    const [mark] = findPassageMarks(text, [{ text: 'Acme Lettings Ltd', page_hint: 2 }]).marks;
    expect(mark?.start).toBe(text.lastIndexOf('Acme'));
  });

  it('falls back to the first occurrence when the cited page does not hold it', () => {
    const text = '--- Page 1 ---\nAcme Lettings Ltd\n--- Page 2 ---\nNothing here.';
    const [mark] = findPassageMarks(text, [{ text: 'Acme Lettings Ltd', page_hint: 2 }]).marks;
    expect(mark?.start).toBe(text.indexOf('Acme'));
  });
});
