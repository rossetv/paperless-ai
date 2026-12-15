/**
 * The questions the idle screen offers: the server's starter questions said
 * the way a person would ask them, each with the sender or the count it came
 * from; or, when the question is kept to documents, questions about those.
 */

import type { Suggestion } from '../../api/ask';
import type { FacetsResponse, LibraryDocument, TaxonomyEntry } from '../../api/types';
import { plural } from './ask';

export interface Idea {
  question: string;
  /** Where the idea comes from (a sender, a count); null when nothing is known. */
  note: string | null;
}

/** "Letter" reads "letter" inside a sentence; a name such as "HMRC" keeps its capitals. */
function inSentence(name: string): string {
  const second = name.charAt(1);
  return second !== '' && second === second.toLowerCase() ? name.charAt(0).toLowerCase() + name.slice(1) : name;
}

/** The longest entry whose name the server's question holds: the name it was built from. */
function namedIn(question: string, entries: TaxonomyEntry[] | undefined): TaxonomyEntry | null {
  let best: TaxonomyEntry | null = null;
  for (const entry of entries ?? []) {
    if (question.includes(entry.name) && entry.name.length > (best?.name.length ?? 0)) best = entry;
  }
  return best;
}

function countNote(entry: TaxonomyEntry): string | null {
  return entry.count !== undefined ? plural(entry.count, 'document') : null;
}

function ideaOf(suggestion: Suggestion, facets: FacetsResponse | undefined, newest: LibraryDocument[]): Idea {
  const { question, kind } = suggestion;
  if (kind === 'recent') {
    const document = newest.find((doc) => doc.title !== null && question.includes(doc.title));
    if (document?.title != null) {
      return { question: `What does “${document.title}” say?`, note: document.correspondent };
    }
    return { question, note: null };
  }
  const list = kind === 'correspondent' ? facets?.correspondents : kind === 'document_type' ? facets?.document_types : facets?.tags;
  const entry = namedIn(question, list);
  if (entry === null) return { question, note: null };
  const name = entry.name;
  if (kind === 'correspondent') return { question: `What was the last thing ${name} sent me?`, note: countNote(entry) };
  if (kind === 'document_type') return { question: `What's in my latest ${inSentence(name)}?`, note: countNote(entry) };
  return { question: `What do I have on ${inSentence(name)}?`, note: countNote(entry) };
}

/** The archive's ideas, each once. */
export function archiveIdeas(
  suggestions: Suggestion[],
  facets: FacetsResponse | undefined,
  newest: LibraryDocument[],
): Idea[] {
  const seen = new Set<string>();
  return suggestions
    .map((suggestion) => ideaOf(suggestion, facets, newest))
    .filter((idea) => {
      if (seen.has(idea.question)) return false;
      seen.add(idea.question);
      return true;
    });
}

/** Questions that make sense of any document the question is kept to. */
export function scopedIdeas(count: number): Idea[] {
  const one = count === 1;
  return [
    { question: one ? 'What is this document about?' : 'What are these documents about?', note: null },
    { question: one ? 'What dates or deadlines does it mention?' : 'What dates or deadlines do they mention?', note: null },
    { question: one ? 'What amounts does it mention?' : 'What amounts do they mention?', note: null },
  ];
}
