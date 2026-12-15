import React from 'react';
import { Icon } from '../../../components/primitives/Icon/Icon';
import styles from './SettingsGroup.module.css';

export interface SettingsGroupProps {
  title: string;
  /** A line under the title: what the group is for. */
  subtitle?: string | undefined;
  /** A warning at the top of the card, for something true of everything in it. */
  note?: string | undefined;
  children: React.ReactNode;
}

/** A titled card of setting rows, named by its title for assistive tech. */
export function SettingsGroup({ title, subtitle, note, children }: SettingsGroupProps): React.ReactElement {
  const titleId = React.useId();
  return (
    <div role="group" aria-labelledby={titleId} className={styles['group']}>
      <div className={styles['head']}>
        <h3 id={titleId} className={styles['title']}>
          {title}
        </h3>
        {subtitle !== undefined && <p className={styles['subtitle']}>{subtitle}</p>}
      </div>
      <div className={styles['card']}>
        {note !== undefined && (
          <p className={styles['note']}>
            <Icon name="warning" size="small" className={styles['note-icon']} />
            <span>{note}</span>
          </p>
        )}
        {children}
      </div>
    </div>
  );
}
