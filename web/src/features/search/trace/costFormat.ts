/** Token and cost chip labels for the live rail, trace panel and answer footer. */

import type { Cost, CostSummary, TokenUsage } from '../../../api/types';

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

/** "4.6k tokens", plus " · 3.1k from cache" only when some prompt tokens were cached. */
function tokensText(tokens: TokenUsage): string {
  const base = tokenCount(tokens.total);
  const cached = tokens.cached ?? 0;
  return cached > 0 ? `${base} · ${compactTokens(cached)} from cache` : base;
}

function costText(usd: number | null | undefined, local: boolean): string {
  if (local) {
    return '$0';
  }
  return usd === null || usd === undefined ? '—' : formatUsd(usd);
}

/**
 * A compact "tokens · cost" label for an LLM phase, or undefined for a non-LLM
 * phase (which carries no tokens). Local provider → "$0"; unpriced usd → "—".
 * Cached prompt tokens add "· N from cache" before the cost.
 */
export function formatCostLabel(
  tokens: TokenUsage | null,
  cost: Cost | null,
): string | undefined {
  if (tokens === null) {
    return undefined;
  }
  return `${tokensText(tokens)} · ${costText(cost?.usd, cost?.local ?? false)}`;
}

/**
 * The whole-query label (e.g. "21.6k tokens · $0.07"), with the same cost rules as
 * `formatCostLabel`, plus "· caching saved $0.0060" when caching saved money.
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

/** "claude-sonnet-5-5" → "Claude Sonnet 5.5"; any other id is shown as given. */
function modelName(id: string): string {
  const m = /^claude-(opus|sonnet|haiku|fable)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?$/.exec(id);
  if (m === null) {
    return id;
  }
  const family = (m[1] ?? '').replace(/^./, (c) => c.toUpperCase());
  return `Claude ${family} ${m[2]}${m[3] !== undefined ? `.${m[3]}` : ''}`;
}

/** Friendly names for a phase's model id(s), joined by ", " as the server sends them. */
export function formatModelLabel(models: string): string {
  return models
    .split(',')
    .map((id) => modelName(id.trim()))
    .join(', ');
}

/** 1 → "1st", 2 → "2nd", 11 → "11th", 21 → "21st". */
export function ordinal(n: number): string {
  const abs = Math.abs(n);
  const mod100 = abs % 100;
  if (mod100 >= 11 && mod100 <= 13) {
    return `${n}th`;
  }
  const mod10 = abs % 10;
  if (mod10 === 1) return `${n}st`;
  if (mod10 === 2) return `${n}nd`;
  if (mod10 === 3) return `${n}rd`;
  return `${n}th`;
}

/**
 * Elapsed milliseconds as `m:ss` (92 000 → "1:32"). A clock that ran backwards
 * reads "0:00".
 */
export function formatElapsed(ms: number): string {
  const totalSeconds = Math.max(0, Math.floor(ms / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}:${String(seconds).padStart(2, '0')}`;
}
