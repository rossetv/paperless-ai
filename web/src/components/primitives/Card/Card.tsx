import { cn } from '../../../lib/cn';
import styles from './Card.module.css';

export type CardElement = 'div' | 'article' | 'section' | 'aside';

export interface CardProps {
  /** The element rendered as the root. Defaults to 'div'. */
  as?: CardElement;
  /** Lifted off the page with a shadow, for a card that stands alone. */
  elevated?: boolean;
  /** 'none' for a card of rows that pad themselves. Defaults to 'regular'. */
  padding?: 'none' | 'regular';
  children: React.ReactNode;
  className?: string | undefined;
}

/** A quiet grouped surface: a faint fill and edge, never glass. */
export function Card({
  as: Element = 'div',
  elevated = false,
  padding = 'regular',
  children,
  className,
}: CardProps): React.ReactElement {
  return (
    <Element
      className={cn(styles['card'], elevated && styles['elevated'], padding === 'regular' && styles['padded'], className)}
    >
      {children}
    </Element>
  );
}
