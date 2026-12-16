import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { Button } from '../../../components/primitives/Button/Button';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import { useReadiness, type ReadinessItem } from '../../../api/readiness';
import { useIndexLive } from '../../../api/indexStatus';
import { queryKeys, useFailedDocuments, useIndexActivity } from '../../../api/hooks';
import { getStats } from '../../../api/client';
import type { SyncProgress } from '../../../api/types';
import { documentCount } from '../../index/format';
import type { FailedConnection, Service } from './ConnectionsStep';
import entry from '../entry.module.css';
import styles from './SetupWizard.module.css';

/** The checklist items that say a service is set up; a failed test makes them untrue. */
const SERVICE_ITEMS: Record<Service, readonly string[]> = {
  paperless: ['paperless_token', 'paperless_reachable'],
  openai: ['openai_key'],
  anthropic: ['anthropic_key'],
  ollama: [],
};

/** The indexer finishes these on its own once setup is done. */
const INDEX_ITEMS = new Set(['index_built', 'embeddings_ready']);

interface Check {
  key: string;
  message: string;
  failed?: boolean;
}

const TAGS_SKIPPED: Check = {
  key: 'tags_skipped',
  message: 'You skipped the tags that mark which documents to read. Choose them in Settings › Paperless.',
};

/**
 * The checklist as the admin should read it: a connection whose test failed is still to do,
 * whatever the server says about its key being set, and tags left at their defaults by a skip
 * are not claimed as set up. The first read is shown apart, as a count.
 */
function split(
  items: readonly ReadinessItem[],
  failed: readonly FailedConnection[],
  tagsSkipped: boolean,
): { todo: Check[]; done: Check[] } {
  const todo: Check[] = [];
  const failedKeys = new Set<string>();
  for (const connection of failed) {
    const keys = SERVICE_ITEMS[connection.service];
    keys.forEach((key) => failedKeys.add(key));
    // The server's own to-do for this service says it better; add ours only when it has none.
    if (!items.some((item) => !item.ok && keys.includes(item.key))) {
      todo.push({ key: `${connection.service}_test`, message: `${connection.name} did not connect. Fix it in Settings.`, failed: true });
    }
  }
  const listed = items.filter((item) => !INDEX_ITEMS.has(item.key));
  for (const item of listed) if (!item.ok) todo.push(item);
  // The default tag ids may exist in Paperless by chance; a skip means nobody chose them.
  if (tagsSkipped && listed.some((item) => item.key === 'pipeline_tags' && item.ok)) {
    failedKeys.add('pipeline_tags');
    todo.push(TAGS_SKIPPED);
  }
  const done = listed.filter((item) => item.ok && !failedKeys.has(item.key));
  return { todo, done };
}

function readCount(progress: SyncProgress | null): string {
  if (progress === null) return 'Starting in a moment.';
  return progress.total !== null
    ? `${progress.done.toLocaleString('en-GB')} of ${documentCount(progress.total)} read`
    : `${documentCount(progress.done)} read so far`;
}

const STATS_POLL_MS = 5_000;

/** The first read of the archive, counted as it goes, with the way to the index to watch it. */
function Reading({ onWatch, onIdle }: { onWatch: () => void; onIdle: () => void }): React.ReactElement {
  const live = useIndexLive();
  const progress = live.data?.sync_progress ?? null;
  const idle = live.data !== undefined && progress === null;
  // The status only says whether a run is going; the checklist says whether the first read is over.
  // Ask for it (each ask pings Paperless) when the indexer first sits idle, when a run ends, and
  // when the count of documents it has handled moves while idle, and when a cycle ends, not on
  // every poll. A small read can end between two polls without a run or a count ever showing;
  // the stats (which do not ping Paperless) date the last cycle, and the checklist reads that date.
  const handled = (live.data?.daemons ?? []).reduce((sum, daemon) => sum + daemon.processed_count, 0);
  const idleAt = idle ? handled : null;
  React.useEffect(() => {
    if (idleAt !== null) onIdle();
  }, [idleAt, onIdle]);
  const cycleEnded = useQuery({ queryKey: queryKeys.stats(), queryFn: getStats, refetchInterval: STATS_POLL_MS, retry: false })
    .data?.last_reconcile_at;
  React.useEffect(() => {
    if (typeof cycleEnded === 'string') onIdle();
  }, [cycleEnded, onIdle]);
  return (
    <ReadingGroup text={readCount(progress)}>
      <a
        href="/index"
        className={styles['watch']}
        onClick={(event) => {
          event.preventDefault();
          onWatch();
        }}
      >
        Watch progress
      </a>
    </ReadingGroup>
  );
}

/** The first read over, with the number of documents it read. */
function ReadingDone(): React.ReactElement {
  // The stats in hand were fetched part-way through the read: count only from those asked after it.
  const stats = useQuery({ queryKey: queryKeys.stats(), queryFn: getStats, refetchOnMount: 'always' });
  const count = stats.isFetching ? undefined : stats.data?.document_count;
  const failed = useFailedDocuments().data?.documents.length ?? 0;
  const lastSync = useIndexActivity().data?.cycles.find((cycle) => cycle.kind === 'sync');
  const unread = failed + (lastSync?.summary['skipped'] ?? 0);
  const read = count === undefined ? 'Your documents are read' : `${documentCount(count)} read`;
  const text =
    unread === 0
      ? count === undefined
        ? 'All your documents are read.'
        : `All ${read}`
      : `${read}, ${unread.toLocaleString('en-GB')} couldn’t be read`;
  return <ReadingGroup text={text} />;
}

function ReadingGroup({ text, children }: { text: string; children?: React.ReactNode }): React.ReactElement {
  return (
    <section className={entry['group']} aria-labelledby="setup-reading-title">
      <h2 id="setup-reading-title" className={entry['group-title']}>
        Reading your documents
      </h2>
      <p className={styles['reading']} role="status">
        {text}
      </p>
      {children}
    </section>
  );
}

function CheckList({ label, checks, ok }: { label: string; checks: Check[]; ok: boolean }): React.ReactElement | null {
  if (checks.length === 0) return null;
  const titleId = `setup-${ok ? 'done' : 'todo'}-title`;
  return (
    <section className={entry['group']} aria-labelledby={titleId}>
      <h2 id={titleId} className={entry['group-title']}>
        {label}
      </h2>
      <ul className={styles['checklist']} aria-label={label}>
        {checks.map((check) => (
          <li key={check.key} className={styles['check']} data-ok={ok} data-failed={check.failed === true || undefined}>
            <span className={styles['dot']} aria-hidden="true" />
            <span>{check.message}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The last step: what is still to do and what is done, and the way into the app. */
export function DoneStep({
  failed,
  tagsSkipped,
  onFinish,
  onBack,
}: {
  failed: readonly FailedConnection[];
  tagsSkipped: boolean;
  /** Opens the app, on Ask or at the path given. */
  onFinish: (path?: string) => void;
  onBack: () => void;
}): React.ReactElement {
  const readiness = useReadiness();
  const data = readiness.data;
  const { todo, done } = data === undefined ? { todo: [], done: [] } : split(data.items, failed, tagsSkipped);
  // Only the first read left: the indexer does that by itself.
  const setUp = data !== undefined && todo.length === 0;
  const reading = data !== undefined && data.items.some((item) => INDEX_ITEMS.has(item.key) && !item.ok);
  const ready = setUp && !reading;
  // A check that failed says so; an empty list must not pass for "nothing is left".
  // It stays so while the retry runs, which would otherwise swap the whole step for the spinner.
  const [checkFailed, setCheckFailed] = React.useState(false);
  if (readiness.isError && !checkFailed) setCheckFailed(true);
  if (data !== undefined && checkFailed) setCheckFailed(false);
  const unchecked = data === undefined && (readiness.isError || checkFailed);
  // Once the read was on view it stays, to say when it is over.
  const [readSeen, setReadSeen] = React.useState(false);
  if (reading && !readSeen) setReadSeen(true);
  const { refetch } = readiness;
  const recheck = React.useCallback(() => void refetch(), [refetch]);

  return (
    <>
      <h1 className={entry['title']} tabIndex={-1}>
        {unchecked
          ? 'Couldn’t check your setup'
          : readiness.isPending
            ? 'Checking your setup'
            : ready
            ? 'Paperless AI is ready'
            : setUp
              ? 'Setup is done'
              : 'A few things are left'}
      </h1>
      {!unchecked && (
        <p className={entry['lede']}>
          {readiness.isPending
            ? 'This takes a moment.'
            : ready
              ? 'Everything is connected and your documents can be searched.'
              : setUp
                ? 'Your documents are being read now. Search finds more of them as the reading goes on.'
                : 'You can start now. What is still to do is also on the Settings page.'}
        </p>
      )}
      <div className={entry['form']}>
        {readiness.isPending && !unchecked && <LoadingState label="Checking each connection" layout="inline" />}
        {unchecked && (
          <div role="alert" className={`${entry['lede']} ${styles['retry']}`}>
            <p>The setup check did not answer. You can start now; what is still to do is on the Settings page.</p>
            <Button variant="secondary" onClick={recheck} disabled={readiness.isFetching}>
              {readiness.isFetching ? 'Checking…' : 'Try again'}
            </Button>
          </div>
        )}
        <CheckList label="Still to do" checks={todo} ok={false} />
        {reading && <Reading onWatch={() => onFinish('/index')} onIdle={recheck} />}
        {readSeen && !reading && <ReadingDone />}
        <CheckList label="Done" checks={done} ok={true} />
        <div className={entry['actions']}>
          <Button variant="ghost" size="large" onClick={onBack}>
            Back
          </Button>
          <Button size="large" onClick={() => onFinish()} className={entry['actions-end']}>
            Start using Paperless AI
          </Button>
        </div>
      </div>
    </>
  );
}
