/** Each settings place's live state in a few words, from what the page already has loaded. */

import { useQuery } from '@tanstack/react-query';
import { getApiKeys, getUsers } from '../../../api/client/access';
import { useIndexStatus } from '../../../api/hooks';
import { queryKeys } from '../../../api/hooks/keys';
import { indexHealth, waitingNotice } from '../../../api/indexStatus';
import type { IndexStatusResponse } from '../../../api/types';
import { aiSummary, firstModel, providersInUse } from '../aiSummary';
import { PROVIDER_NAMES } from '../providerSwitch';
import type { PageProps } from '../pageProps';
import type { StatusTone } from '../StatusRow/StatusRow';

export function plural(count: number, one: string, many: string): string {
  return `${count.toLocaleString()} ${count === 1 ? one : many}`;
}

/** "Up to date", "Reading 200 of 2,423", or what is wrong. */
export function indexState(status: IndexStatusResponse | undefined): { tone: StatusTone; label: string } | undefined {
  if (status === undefined) return undefined;
  const health = indexHealth(status);
  if (health === 'down') return { tone: 'err', label: 'Offline' };
  if (health === 'degraded') return { tone: 'err', label: 'Some workers stopped' };
  const waiting = waitingNotice(status);
  if (waiting !== null) return { tone: 'untested', label: waiting };
  const progress = status.sync_progress;
  if (progress != null && progress.total != null && progress.total > progress.done) {
    const verb = status.rebuilding != null ? 'Rebuilding' : 'Reading';
    return { tone: 'testing', label: `${verb} ${progress.done.toLocaleString()} of ${progress.total.toLocaleString()}` };
  }
  if (status.rebuilding != null) return { tone: 'testing', label: 'Rebuilding' };
  return { tone: 'ok', label: 'Up to date' };
}

/** A connection's state in a phrase: "Connected · 2,423 documents", "Can't connect". */
function connectionPhrase(tone: StatusTone, label: string): string {
  if (tone === 'err') return 'Can’t connect';
  if (tone === 'testing') return 'Checking…';
  return label;
}

export interface Summaries {
  paperless: { tone: StatusTone; label: string };
  ai: string;
  /** Each provider in use with whether it answers. */
  providers: { name: string; tone: StatusTone; label: string }[];
  reading: string;
  sorting: string;
  search: string;
  /** Undefined until the lists have loaded. */
  users: number | undefined;
  keys: number | undefined;
  index: { tone: StatusTone; label: string } | undefined;
  system: string;
}

/**
 * The state of every place. People are counted from their lists, which only the overview asks
 * for (`fetchPeople`); elsewhere they are shown once loaded.
 */
export function useSummaries({ values, catalogue, connections }: PageProps, fetchPeople: boolean): Summaries {
  const users = useQuery({ queryKey: queryKeys.users(), queryFn: getUsers, enabled: fetchPeople });
  const keys = useQuery({ queryKey: queryKeys.apiKeys(), queryFn: getApiKeys, enabled: fetchPeople });
  const index = useIndexStatus();
  const paperless = connections.status('paperless');
  const limit = Number(values['CLASSIFY_TAG_LIMIT'] ?? 0);
  const topK = Number(values['SEARCH_TOP_K'] ?? 0);
  const level = String(values['LOG_LEVEL'] ?? '');
  const liveKeys = keys.data?.keys.filter((key) => key.revoked_at === null).length;
  return {
    paperless: { tone: paperless.tone, label: connectionPhrase(paperless.tone, paperless.label) },
    ai: aiSummary(values),
    providers: providersInUse(values).map((provider) => {
      const status = connections.status(provider);
      return { name: PROVIDER_NAMES[provider], tone: status.tone, label: connectionPhrase(status.tone, status.label) };
    }),
    reading: firstModel(values, 'ocr', catalogue),
    sorting: limit > 0 ? `Up to ${plural(limit, 'tag', 'tags')}` : 'No tags added',
    search: `${plural(topK, 'document', 'documents')} per answer`,
    users: users.data?.users.length,
    keys: liveKeys,
    index: index.isError ? undefined : indexState(index.data),
    system: `Logs: ${level.charAt(0).toUpperCase()}${level.slice(1).toLowerCase()}`,
  };
}
