import { cn } from '../../../lib/cn';
import styles from './IconButton.module.css';

export interface IconButtonProps extends Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, 'type' | 'aria-label'> {
  /** Required: icon-only controls have no visible text, so this becomes the aria-label. */
  label: string;
  ref?: React.Ref<HTMLButtonElement>;
  /** The icon to show. */
  children: React.ReactNode;
  /** HTML button type attribute. Defaults to 'button'. */
  type?: 'button' | 'submit' | 'reset';
  /** small = 28px (inside a chip or field), default = 36px, large = 40px (top-bar avatar). */
  size?: 'small' | 'default' | 'large';
}

/** A round icon-only button; `label` becomes its aria-label. Its hit area is at least 44px. */
export function IconButton({
  label,
  children,
  type = 'button',
  size = 'default',
  className,
  ...rest
}: IconButtonProps): React.ReactElement {
  return (
    <button
      type={type}
      aria-label={label}
      className={cn(styles['icon-button'], size !== 'default' && styles[size], className)}
      {...rest}
    >
      {children}
    </button>
  );
}
