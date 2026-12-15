import React from 'react';
import { cn } from '../../../lib/cn';
import styles from './Brand.module.css';

export interface BrandProps {
  /** Font size in px. Defaults to 15. */
  size?: number;
  'data-testid'?: string;
  className?: string;
}

/** The wordmark: "Paperless" with a quieter "AI". It is text, so it reads as the product name. */
export function Brand({ size = 15, 'data-testid': testId, className }: BrandProps): React.ReactElement {
  return (
    <span className={cn(styles['brand'], className)} style={{ fontSize: size }} data-testid={testId}>
      Paperless <span className={styles['ai']}>AI</span>
    </span>
  );
}
