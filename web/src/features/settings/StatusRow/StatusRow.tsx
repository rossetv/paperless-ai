import React from 'react';
import { cn } from '../../../lib/cn';
import { Button } from '../../../components/primitives/Button/Button';
import { SettingRow } from '../SettingRow/SettingRow';
import styles from './StatusRow.module.css';

export type StatusTone = 'ok' | 'err' | 'off' | 'untested' | 'testing';

export interface StatusRowProps {
  /** The service, as its card names it; the Test button says which it tests. */
  name: string;
  /** The row's label, when not the service's name. */
  label?: string | undefined;
  status: { tone: StatusTone; label: string };
  onTest: () => void;
}

/** One connection's line: whether it answers, in words, and a Test that checks it now. */
export function StatusRow({ name, label = name, status, onTest }: StatusRowProps): React.ReactElement {
  return (
    <SettingRow label={label}>
      <div className={styles['status-line']}>
        <p role="status" className={cn(styles['status'], styles[status.tone])}>
          <span className={styles['dot']} aria-hidden="true" />
          {/* Heard alone, "Connected" would not say which connection. */}
          <span className="visually-hidden">{name}: </span>
          {/* Keyed so a new verdict fades in rather than swapping in place. */}
          <span key={status.label} className={styles['label']}>
            {status.label}
          </span>
        </p>
        <Button
          size="small"
          variant="secondary"
          aria-label={`Test ${name}`}
          onClick={onTest}
          className={styles['test']}
        >
          Test
        </Button>
      </div>
    </SettingRow>
  );
}
