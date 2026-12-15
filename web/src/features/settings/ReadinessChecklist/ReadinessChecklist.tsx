import React from 'react';
import { Link } from 'react-router-dom';
import { cn } from '../../../lib/cn';
import { ApiError } from '../../../api/client';
import { SettingsGroup } from '../SettingsGroup/SettingsGroup';
import { isFirstSync, openItems, useReadiness } from '../../../api/readiness';
import type { ReadinessItem } from '../../../api/readiness';
import styles from './ReadinessChecklist.module.css';

function Check({ item }: { item: ReadinessItem }): React.ReactElement {
  const syncing = !item.ok && isFirstSync(item);
  return (
    <li className={cn(styles['item'], item.ok ? styles['ok'] : syncing ? styles['wait'] : styles['todo'])}>
      <span className={styles['dot']} aria-hidden="true" />
      <span className={styles['message']}>
        <span className="visually-hidden">{item.ok ? 'Done: ' : syncing ? 'In progress: ' : 'To do: '}</span>
        {item.message}
      </span>
    </li>
  );
}

/**
 * What is set up and what is left, as the server sees it. When everything passes it folds to
 * one line; what is still to do comes first, with a way back into the setup wizard.
 */
export function ReadinessChecklist(): React.ReactElement | null {
  const query = useReadiness();
  const [showAll, setShowAll] = React.useState(false);
  const data = query.data;

  // A server older than the checklist has nothing to report.
  if (data === undefined && query.error instanceof ApiError && query.error.status === 404) return null;

  let body: React.ReactNode;
  if (data === undefined && query.isError) {
    body = (
      <div className={styles['line']} role="alert">
        <span className={cn(styles['dot'], styles['dot-bad'])} aria-hidden="true" />
        <span className={styles['message']}>
          Could not check the setup.
        </span>
        <button
          type="button"
          className={styles['action']}
          onClick={() => void query.refetch()}
          disabled={query.isFetching}
        >
          {query.isFetching ? 'Checking…' : 'Try again'}
        </button>
      </div>
    );
  } else if (data === undefined) {
    body = (
      <p className={styles['line']} role="status">
        <span className={cn(styles['dot'], styles['dot-wait'])} aria-hidden="true" />
        <span className={styles['message']}>Checking the setup…</span>
      </p>
    );
  } else {
    const todo = openItems(data.items);
    const syncing = data.items.filter((item) => !item.ok && isFirstSync(item));
    const done = data.items.filter((item) => item.ok);
    const folded = todo.length === 0 && syncing.length === 0 && !showAll;
    body = (
      <>
        <div className={styles['line']}>
          <span
            className={cn(styles['dot'], todo.length === 0 ? styles['dot-ok'] : styles['dot-bad'])}
            aria-hidden="true"
          />
          <span className={styles['message']}>
            {todo.length === 0
              ? syncing.length > 0
                ? 'Everything is set up. First sync running.'
                : 'Everything is set up.'
              : `${todo.length} ${todo.length === 1 ? 'thing' : 'things'} left to set up.`}
          </span>
          {todo.length > 0 && (
            // The wizard picks up at the first step still open.
            <Link to="/setup" className={cn(styles['action'], styles['continue'])}>
              Continue setup
            </Link>
          )}
          {done.length > 0 && (
            <button
              type="button"
              className={styles['action']}
              aria-expanded={showAll}
              onClick={() => setShowAll((open) => !open)}
            >
              {showAll ? 'Hide passed checks' : 'Show passed checks'}
            </button>
          )}
        </div>
        {!folded && (
          <ul className={styles['list']} aria-label="Setup checks">
            {todo.map((item) => (
              <Check key={item.key} item={item} />
            ))}
            {syncing.map((item) => (
              <Check key={item.key} item={item} />
            ))}
            {showAll && done.map((item) => <Check key={item.key} item={item} />)}
          </ul>
        )}
      </>
    );
  }

  return (
    <SettingsGroup title="Setup" subtitle="What this server still needs before it can index and answer.">
      {body}
    </SettingsGroup>
  );
}
