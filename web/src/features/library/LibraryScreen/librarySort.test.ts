import { describe, it, expect } from 'vitest';
import type { LibraryDocument } from '../../../api/types';
import { SORT_CHOICES, choiceFor, defaultDescending, groupDocuments } from './librarySort';

function doc(id: number, over: Partial<LibraryDocument> = {}): LibraryDocument {
  return {
    id,
    title: `Doc ${id}`,
    correspondent: 'Brightwave Energy',
    document_type: 'Bills',
    created: '2026-12-04',
    tags: [],
    page_count: 1,
    paperless_url: '',
    ...over,
  };
}

describe('groupDocuments', () => {
  it('groups a date-ordered list by month, with the year as the second line', () => {
    const groups = groupDocuments(
      [doc(1, { created: '2026-12-04' }), doc(2, { created: '2026-12-01' }), doc(3, { created: '2026-11-27' }), doc(4, { created: null })],
      'created',
    );
    expect(groups.map((g) => [g.label, g.sub, g.documents.map((d) => d.id)])).toEqual([
      ['December', '2026', [1, 2]],
      ['November', '2026', [3]],
      ['No date', null, [4]],
    ]);
  });

  it('groups by sender and names a missing one', () => {
    const groups = groupDocuments(
      [doc(1), doc(2), doc(3, { correspondent: 'Lumen Fibre' }), doc(4, { correspondent: null })],
      'sender',
    );
    expect(groups.map((g) => g.label)).toEqual(['Brightwave Energy', 'Lumen Fibre', 'Unknown sender']);
  });

  it('groups by type and names a missing one', () => {
    const groups = groupDocuments([doc(1), doc(2, { document_type: null })], 'type');
    expect(groups.map((g) => g.label)).toEqual(['Bills', 'No type']);
  });

  it('gives a heading that recurs a key of its own, so no two groups share one', () => {
    const groups = groupDocuments(
      [doc(1), doc(2, { correspondent: 'Lumen Fibre' }), doc(3)],
      'sender',
    );
    expect(groups.map((g) => g.label)).toEqual(['Brightwave Energy', 'Lumen Fibre', 'Brightwave Energy']);
    expect(new Set(groups.map((g) => g.key)).size).toBe(3);
  });

  it('keeps a title-ordered list as one group with no heading', () => {
    const groups = groupDocuments([doc(1), doc(2, { correspondent: 'Lumen Fibre' })], 'title');
    expect(groups).toHaveLength(1);
    expect(groups[0]!.label).toBeNull();
  });
});

describe('sort choices', () => {
  it('offers every key in both directions and finds the choice for a pair', () => {
    expect(SORT_CHOICES).toHaveLength(8);
    expect(choiceFor('sender', true).label).toBe('Sender Z to A');
    expect(choiceFor('created', false).label).toBe('Oldest');
  });

  it('reads only dates newest first by default', () => {
    expect(defaultDescending('created')).toBe(true);
    expect(defaultDescending('title')).toBe(false);
  });
});
