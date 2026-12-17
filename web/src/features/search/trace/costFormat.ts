/** The token and cost label shown under an answer. */

import type { CostSummary } from '../../../api/types';

/** Compact a token count: 980 → "980", 1234 → "1.2k", 21600 → "21.6k", 123400 → "123k". */
export function compactTokens(total: number): string {
  if (total < 1000) {
    return String(total);
  }
  const oneDecimal = (total / 1000).toFixed(1);
  const text = Number(oneDecimal) < 100 ? oneDecimal : String(Math.round(total / 1000));
  return `${text.replace(/\.0$/, '')}k`;
}

/** Format a dollar cost: $0 for zero, a precise small figure otherwise. */
export function formatUsd(usd: number): string {
  if (usd === 0) {
    return '$0';
  }
  if (usd >= 1) {
    return `$${usd.toFixed(2)}`;
  }
  // Sub-dollar: up to 4 decimals, trailing zeros trimmed (0.0040 → "$0.004").
  const trimmed = usd.toFixed(4).replace(/0+$/, '').replace(/\.$/, '');
  // A positive cost that rounds to $0.0000 still gets an honest floor.
  return trimmed === '0' ? '<$0.0001' : `$${trimmed}`;
}

/** Dollars saved by caching: four decimals under a dollar ("$0.0060"), else two. */
export function formatSavedUsd(usd: number): string {
  if (usd >= 1) {
    return `$${usd.toFixed(2)}`;
  }
  const fixed = usd.toFixed(4);
  return fixed === '0.0000' ? '<$0.0001' : `$${fixed}`;
}

/** "4.6k tokens", or "1 token". */
function tokenCount(total: number): string {
  return `${compactTokens(total)} token${total === 1 ? '' : 's'}`;
}

function costText(usd: number | null | undefined, local: boolean): string {
  if (local) {
    return '$0';
  }
  return usd === null || usd === undefined ? '—' : formatUsd(usd);
}

/**
 * The whole-query label (e.g. "21.6k tokens · $0.07"), with the unpriced cost shown as "—", local as "$0", plus "· caching saved $0.0060" when caching saved money.
 * Undefined when no LLM call was made.
 */
export function formatSummaryCostLabel(
  summary: CostSummary,
): string | undefined {
  if (summary.tokens.total === 0 && summary.llm_calls === 0) {
    return undefined;
  }
  const label = `${tokenCount(summary.tokens.total)} · ${costText(summary.usd, summary.local)}`;
  const saved = summary.cache_saved_usd ?? 0;
  return saved > 0 ? `${label} · caching saved ${formatSavedUsd(saved)}` : label;
}

