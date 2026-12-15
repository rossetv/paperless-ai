import type React from 'react';
import styles from './Background.module.css';

export interface BackgroundProps {
  /** How strongly the light shows, from 0 to 1; changes fade. */
  glow: number;
}

/** The calm living background behind every screen: one faint accent light drifting slowly, and grain. */
export function Background({ glow }: BackgroundProps): React.ReactElement {
  return (
    <div className={styles['bg']} aria-hidden="true" data-testid="background">
      <div className={styles['lights']} style={{ '--glow': glow } as React.CSSProperties}>
        <i className={styles['near']} />
        <i className={styles['far']} />
      </div>
      <div className={styles['grain']} />
    </div>
  );
}
