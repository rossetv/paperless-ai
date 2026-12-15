import React from 'react';
import { cn } from '../../../lib/cn';
import styles from './PageHeader.module.css';

export interface PageHeaderProps {
  /** The page's one h1. */
  title: React.ReactNode;
  /** A line under the title: what the page is for, or a count ("4 of 22 documents"). */
  description?: React.ReactNode;
  /** Actions beside the title, such as one primary Button. */
  actions?: React.ReactNode;
  className?: string | undefined;
}

/** The top of a page in the column: a large title, a quiet line under it, actions to the right. */
export function PageHeader({ title, description, actions, className }: PageHeaderProps): React.ReactElement {
  return (
    <header className={cn(styles['header'], className)}>
      <div className={styles['row']}>
        <h1 className={styles['title']}>{title}</h1>
        {actions !== undefined && <div className={styles['actions']}>{actions}</div>}
      </div>
      {description !== undefined && <p className={styles['description']}>{description}</p>}
    </header>
  );
}
