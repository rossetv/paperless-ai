import React from 'react';
import { Icon } from '../../../components/primitives/Icon/Icon';
import styles from './SettingsGroup.module.css';

export interface SettingsGroupProps {
  /** Without a title the card is named by `label` alone. */
  title?: string | undefined;
  label?: string | undefined;
  /** An id for the group, so a link can land on it. */
  id?: string | undefined;
  /** A line under the title: what the group is for. */
  subtitle?: string | undefined;
  /** A warning at the top of the card, for something true of everything in it. */
  note?: string | undefined;
  children: React.ReactNode;
}

/** A titled card of setting rows, named by its title for assistive tech. */
export function SettingsGroup({ title, label, id, subtitle, note, children }: SettingsGroupProps): React.ReactElement {
  const titleId = React.useId();
  return (
    <div
      role="group"
      id={id}
      {...(title !== undefined ? { 'aria-labelledby': titleId } : { 'aria-label': label })}
      className={styles['group']}
    >
      {title !== undefined && (
        <div className={styles['head']}>
          <h2 id={titleId} className={styles['title']}>
            {title}
          </h2>
          {subtitle !== undefined && <p className={styles['subtitle']}>{subtitle}</p>}
        </div>
      )}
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
