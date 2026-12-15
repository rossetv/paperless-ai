import { glowFor, screenOf, settingsPush, slideDirection, tabFor, tabLinks } from './screens';

describe('tabFor', () => {
  it('keeps a document opened from an answer under Ask, and one from the library under Library', () => {
    expect(tabFor('/document/7', false, '?q=rent')).toBe('ask');
    expect(tabFor('/library/document/7', false)).toBe('library');
  });

  it('puts a document linked to directly, with no question, under Library, where its bar leads back to', () => {
    expect(tabFor('/document/7', false, '')).toBe('library');
  });

  it('puts the index under Settings for an admin and on its own tab for anyone else', () => {
    expect(tabFor('/index', true)).toBe('settings');
    expect(tabFor('/index', false)).toBe('index');
    expect(tabLinks(false).map((link) => link.tab)).toEqual(['ask', 'library', 'index']);
  });

  it('marks every settings page as Settings', () => {
    expect(tabFor('/settings/keys', true)).toBe('settings');
  });
});

describe('screenOf', () => {
  it('treats the settings pages as one screen and each document as a screen of its own', () => {
    expect(screenOf('/settings/users')).toBe(screenOf('/index'));
    expect(screenOf('/library/document/1')).not.toBe(screenOf('/library'));
  });
});

describe('slideDirection', () => {
  it('slides the way the nav moves between tabs, and not at all to or from a document', () => {
    expect(slideDirection('/', '/library')).toBe(1);
    expect(slideDirection('/settings', '/library')).toBe(-1);
    expect(slideDirection('/library', '/library/document/3')).toBe(0);
  });
});

describe('settingsPush', () => {
  it('pushes a page in from the settings list, pops back to it, and only fades between pages', () => {
    expect(settingsPush('/settings', '/settings/ai')).toBe(1);
    expect(settingsPush('/settings', '/index')).toBe(1);
    expect(settingsPush('/settings/ai', '/settings')).toBe(-1);
    expect(settingsPush('/settings/ai', '/settings/reading')).toBe(0);
  });
});

describe('glowFor', () => {
  it('glows most on the empty Ask screen, less behind an answer, least behind a document', () => {
    const idle = glowFor('/', '');
    const answer = glowFor('/', '?q=rent');
    const document = glowFor('/document/2', '');
    expect(idle).toBeGreaterThan(answer);
    expect(answer).toBeGreaterThan(document);
  });
});
