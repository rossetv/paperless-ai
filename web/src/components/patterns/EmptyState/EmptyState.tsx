import React from 'react';
import { Icon } from '../../primitives/Icon/Icon';
import type { IconName } from '../../primitives/Icon/Icon';
import { cn } from '../../../lib/cn';
import styles from './EmptyState.module.css';

export interface EmptyStateProps {
  /** A quiet icon above the message. Most empty states need none: the words carry it. */
  icon?: IconName;
  /** Primary message explaining the empty state. */
  message: string;
  /** Element for the message; a heading when the empty state is the page's main content. */
  messageAs?: 'p' | 'h1';
  /** Optional secondary text below the message. */
  description?: string;
  /** Optional call to action, typically a `Button`, shown below the message. */
  action?: React.ReactNode;
  className?: string;
}

/**
 * What an empty list or result says: a plain message in the column, an
 * optional description, and usually one way forward (`action`).
 */
export function EmptyState({
  icon,
  message,
  messageAs: Message = 'p',
  description,
  action,
  className,
}: EmptyStateProps): React.ReactElement {
  const rootClasses = cn(styles['empty-state'], className);

  return (
    <div className={rootClasses}>
      {icon !== undefined && (
        <span className={styles['icon']} aria-hidden="true">
          <Icon name={icon} size="large" />
        </span>
      )}

      <Message className={cn(styles['message'], Message === 'h1' && styles['message-heading'])}>{message}</Message>

      {description !== undefined && (
        <p className={styles['description']}>{description}</p>
      )}

      {action !== undefined && (
        <div className={styles['action']}>{action}</div>
      )}
    </div>
  );
}
