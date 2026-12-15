import { describe, expect, it } from 'vitest';
import { archiveIdeas } from './ideas';

describe('archiveIdeas', () => {
  it('shows the server’s question as sent, noted with its sender or its count', () => {
    expect(
      archiveIdeas([
        {
          question: 'What does “Lease renewal” say?',
          kind: 'recent',
          sender: 'Elmfield Lettings',
          count: null,
        },
        { question: 'What’s in my latest letter?', kind: 'document_type', sender: null, count: 12 },
        { question: 'What’s filed under Tax?', kind: 'tag', count: 1 },
      ]),
    ).toEqual([
      { question: 'What does “Lease renewal” say?', note: 'Elmfield Lettings' },
      { question: 'What’s in my latest letter?', note: '12 documents' },
      { question: 'What’s filed under Tax?', note: '1 document' },
    ]);
  });

  it('gives no note when an older server sends neither', () => {
    expect(archiveIdeas([{ question: 'What did Acme send me?', kind: 'correspondent' }])).toEqual([
      { question: 'What did Acme send me?', note: null },
    ]);
  });

  it('offers a question once', () => {
    const twice = { question: 'What’s filed under Tax?', kind: 'tag' as const, count: 3 };
    expect(archiveIdeas([twice, twice])).toHaveLength(1);
  });
});
