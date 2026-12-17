/** A stored conversation read back as the thread's turns. */

import type { AskResponse } from '../../api/ask';
import type { ConversationResponse, ConversationTurn } from '../../api/types';
import { scopeIds, type AskTurn } from './ask';

/** The stand-in answers of turns kept as text only, told apart from real ones by identity. */
const textOnly = new WeakSet<AskResponse>();

/** Whether a turn's answer was kept as its text alone, with no sources, blocks or cost. */
export function isTextOnly(result: AskResponse): boolean {
  return textOnly.has(result);
}

function textOnlyResult(answer: string): AskResponse {
  const result = {
    answer,
    sources: [],
    plan: { specs: [] },
    stats: { llm_calls: 0, latency_ms: 0, refined: false },
    trace: { phases: [] },
    cost: { tokens: { prompt: 0, completion: 0, reasoning: 0, total: 0 }, usd: 0, local: false, llm_calls: 0 },
    outcome_kind: 'answered',
    answer_status: 'direct',
  } as unknown as AskResponse;
  textOnly.add(result);
  return result;
}

function turnOf(turn: ConversationTurn): AskTurn {
  const stored = turn.filters;
  return {
    question: turn.question,
    documentIds: scopeIds(stored?.document_ids ?? []),
    filters: {
      tag_ids: stored?.tag_ids ?? [],
      correspondent_id: stored?.correspondent_id ?? null,
      document_type_id: stored?.document_type_id ?? null,
      date_from: stored?.date_from ?? null,
      date_to: stored?.date_to ?? null,
    },
    result: turn.result === null ? textOnlyResult(turn.answer) : (turn.result as AskResponse),
  };
}

/**
 * The conversation's turns as the thread holds them, oldest first. The newest
 * answer names the conversation, as a live one does, so a follow-up continues it.
 */
export function turnsOf(conversation: ConversationResponse): AskTurn[] {
  const turns = conversation.turns.map(turnOf);
  const last = turns[turns.length - 1];
  if (last !== undefined) {
    const named = { ...last.result, conversation_id: conversation.id };
    if (isTextOnly(last.result)) textOnly.add(named);
    turns[turns.length - 1] = { ...last, result: named };
  }
  return turns;
}
