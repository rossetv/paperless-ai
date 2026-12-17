import { describe, it, expect } from 'vitest';
import { isToolPhase, toolStepRunning, toolStepSummary } from './toolSteps';

describe('toolStepSummary', () => {
  it('words a semantic search with its query and result count', () => {
    expect(toolStepSummary('semantic_search', { query: 'electricity bill', results: 12, chars: 900 })).toBe(
      "Searched 'electricity bill' · 12 results",
    );
    expect(toolStepSummary('semantic_search', { query: 'x', results: 1 })).toBe("Searched 'x' · 1 result");
  });

  it('words a keyword lookup with its document count', () => {
    expect(toolStepSummary('keyword_search', { query: 'invoice', results: 40 })).toBe("Looked up keywords 'invoice' · 40 documents");
    expect(toolStepSummary('keyword_search', { results: 3 })).toBe('Looked up documents · 3 documents');
  });

  it('words a read with the documents and the characters', () => {
    expect(toolStepSummary('fetch_documents', { document_ids: [1, 2, 3], chars: 41_200 })).toBe('Read 3 documents · 41k characters');
    expect(toolStepSummary('fetch_documents', { document_ids: [9], chars: 800 })).toBe('Read 1 document · 800 characters');
  });

  it('words the filter listing and the answer', () => {
    expect(toolStepSummary('list_filters', {})).toBe('Listed filters');
    expect(toolStepSummary('answer', { chars: 10 })).toBe('Wrote the answer');
  });

  it('says plainly that a step the limit stopped did not run', () => {
    expect(toolStepSummary('semantic_search', { query: 'x', results: 0, not_run: true })).toBe("Did not search 'x': limit reached");
    expect(toolStepSummary('keyword_search', { query: 'x', results: 0, not_run: true })).toBe("Did not look up keywords 'x': limit reached");
    expect(toolStepSummary('fetch_documents', { document_ids: [1, 2], not_run: true })).toBe('Did not read documents: limit reached');
    expect(toolStepSummary('semantic_search', { query: 'x', results: 0, not_run: false })).toBe("Searched 'x' · 0 results");
  });

  it('renders an unknown tool generically and survives bad detail', () => {
    expect(toolStepSummary('weigh_things', {})).toBe('Looked something up');
    expect(toolStepSummary('semantic_search', { query: 5, results: 'many' } as never)).toBe('Searched the archive');
  });
});

describe('toolStepRunning', () => {
  it('words a step while it runs', () => {
    expect(toolStepRunning('semantic_search')).toBe('Searching your documents');
    expect(toolStepRunning('fetch_documents')).toBe('Reading documents');
    expect(toolStepRunning('answer')).toBe('Writing the answer');
    expect(toolStepRunning('weigh_things')).toBe('Looking something up');
  });
});

describe('isToolPhase', () => {
  it('tells the old pipeline phases from tool steps', () => {
    expect(isToolPhase('retrieve')).toBe(false);
    expect(isToolPhase('synthesise')).toBe(false);
    expect(isToolPhase('semantic_search')).toBe(true);
    expect(isToolPhase('answer')).toBe(true);
    expect(isToolPhase('anything_new')).toBe(true);
  });
});
