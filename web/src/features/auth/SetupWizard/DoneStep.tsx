import React from 'react';
import { Button } from '../../../components/primitives/Button/Button';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import { useReadiness, type ReadinessItem } from '../../../api/readiness';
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

/**
 * The checklist as the admin should read it: a connection whose test failed is still to do,
 * whatever the server says about its key being set.
 */
function split(items: readonly ReadinessItem[], failed: readonly FailedConnection[]): { todo: Check[]; done: Check[] } {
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
  for (const item of items) if (!item.ok) todo.push(item);
  const done = items.filter((item) => item.ok && !failedKeys.has(item.key));
  return { todo, done };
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
  onFinish,
  onBack,
}: {
  failed: readonly FailedConnection[];
  onFinish: () => void;
  onBack: () => void;
}): React.ReactElement {
  const readiness = useReadiness();
  const data = readiness.data;
  const { todo, done } = data === undefined ? { todo: [], done: [] } : split(data.items, failed);
  const ready = data?.ready === true && todo.length === 0;
  // Only the first sync left: the indexer does that by itself.
  const setUp = data !== undefined && todo.every((check) => INDEX_ITEMS.has(check.key));

  return (
    <>
      <h1 className={entry['title']} tabIndex={-1}>
        {ready ? 'Paperless AI is ready' : setUp ? 'Setup is done' : 'A few things are left'}
      </h1>
      <p className={entry['lede']}>
        {ready
          ? 'Everything is connected and your documents can be searched.'
          : setUp
            ? 'Your documents are being read now. Search covers more of them as the first sync goes on.'
            : 'You can start now. What is still to do is also on the Settings page.'}
      </p>
      <div className={entry['form']}>
        {readiness.isPending && <LoadingState label="Checking your setup" layout="inline" />}
        <CheckList label="Still to do" checks={todo} ok={false} />
        <CheckList label="Done" checks={done} ok={true} />
        <div className={entry['actions']}>
          <Button variant="ghost" size="large" onClick={onBack}>
            Back
          </Button>
          <Button size="large" onClick={onFinish} className={entry['actions-end']}>
            Start using Paperless AI
          </Button>
        </div>
      </div>
    </>
  );
}
