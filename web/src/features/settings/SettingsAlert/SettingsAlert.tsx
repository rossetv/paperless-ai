import React from 'react';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { IconButton } from '../../../components/primitives/IconButton/IconButton';
import styles from './SettingsAlert.module.css';

export interface SettingsAlertProps {
  message: string;
  onDismiss: () => void;
}

/** A problem that stays in the page, under its title, until it is dismissed or the next save. */
export function SettingsAlert({ message, onDismiss }: SettingsAlertProps): React.ReactElement {
  return (
    <div className={styles['alert']} role="alert">
      <span className={styles['dot']} aria-hidden="true" />
      <p className={styles['message']}>{message}</p>
      <IconButton label="Dismiss" size="small" onClick={onDismiss}>
        <Icon name="close" size="small" />
      </IconButton>
    </div>
  );
}
