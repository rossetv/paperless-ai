import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { Button } from '../../../components/primitives/Button/Button';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import { getReadiness } from './setupApi';
import entry from '../entry.module.css';
import styles from './SetupWizard.module.css';

/** The last step: what the checklist says now, and the way into the app. */
export function DoneStep({ onFinish, onBack }: { onFinish: () => void; onBack: () => void }): React.ReactElement {
  const readiness = useQuery({
    queryKey: ['setup', 'readiness'],
    queryFn: () => getReadiness(),
    staleTime: 0,
    retry: false,
  });
  const ready = readiness.data?.ready === true;

  return (
    <>
      <h1 className={entry['title']} tabIndex={-1}>
        {ready ? 'Paperless AI is ready' : 'Setup is done'}
      </h1>
      <p className={entry['lede']}>
        {ready
          ? 'Everything is connected and your documents can be searched.'
          : 'You can start now. Anything still open below is also on the Settings page.'}
      </p>
      <div className={entry['form']}>
        {readiness.isPending && <LoadingState label="Checking your setup" layout="inline" />}
        {readiness.data !== undefined && (
          <ul className={styles['checklist']} aria-label="Setup checklist">
            {readiness.data.items.map((item) => (
              <li key={item.key} className={styles['check']} data-ok={item.ok}>
                <span className={styles['dot']} aria-hidden="true" />
                <span>
                  <span className="visually-hidden">{item.ok ? 'Done: ' : 'Still to do: '}</span>
                  {item.message}
                </span>
              </li>
            ))}
          </ul>
        )}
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
