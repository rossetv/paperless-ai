import React from 'react';
import { cn } from '../../../lib/cn';
import styles from './Avatar.module.css';

export interface AvatarProps {
  /** One or two characters. */
  initials: string;
  /** A background in place of the neutral fill, such as a token: `var(--colour-fill-pressed)`. */
  colour?: string;
  /** Diameter in px. Defaults to 36. */
  size?: number;
  'data-testid'?: string;
  className?: string;
}

/** A round initials badge; decorative, so the person's name must be said beside it. */
export function Avatar({ initials, colour, size = 36, 'data-testid': testId, className }: AvatarProps): React.ReactElement {
  return (
    <span
      className={cn(styles['avatar'], className)}
      style={{
        width: size,
        height: size,
        fontSize: Math.round(size * 0.36),
        ...(colour !== undefined ? { background: colour } : {}),
      }}
      aria-hidden="true"
      data-testid={testId}
    >
      {initials}
    </span>
  );
}
