/**
 * The questions the idle screen offers: the server's starter questions, each
 * noted with the sender or the count it came from; or, when the question is
 * kept to documents, questions about those.
 */

import type { Suggestion } from '../../api/ask';
import { plural } from './ask';

export interface Idea {
  question: string;
  /** Where the idea comes from (a sender, a count); null when nothing is known. */
  note: string | null;
}

/** The archive's ideas, each once. */
export function archiveIdeas(suggestions: Suggestion[]): Idea[] {
  const seen = new Set<string>();
  const ideas: Idea[] = [];
  for (const { question, sender, count } of suggestions) {
    if (seen.has(question)) continue;
    seen.add(question);
    ideas.push({ question, note: sender ?? (count != null ? plural(count, 'document') : null) });
  }
  return ideas;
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
