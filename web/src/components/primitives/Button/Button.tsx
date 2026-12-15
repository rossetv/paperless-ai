import { cn } from '../../../lib/cn';
import { Icon, type IconName } from '../Icon/Icon';
import styles from './Button.module.css';

/**
 * - primary: the one amber action of a view (Save, Add user).
 * - secondary: a quiet filled pill, the default for everything else.
 * - ghost: no fill until hovered (Cancel, Discard).
 * - destructive: red text on a red wash, for what cannot be undone.
 */
export type ButtonVariant = 'primary' | 'secondary' | 'destructive' | 'ghost';

/** small = 32px, default = 36px, large = 48px (a sheet's full-width actions). */
export type ButtonSize = 'small' | 'default' | 'large';

export interface ButtonProps extends Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, 'type'> {
  /** Defaults to 'primary'. */
  variant?: ButtonVariant;
  size?: ButtonSize;
  /** HTML button type attribute. Defaults to 'button', so a button never submits by accident. */
  type?: 'button' | 'submit' | 'reset';
  ref?: React.Ref<HTMLButtonElement>;
  /** A leading icon. */
  icon?: IconName;
  children: React.ReactNode;
}

/** A pill-shaped native `<button>`; its hit area is at least 44px tall whatever its size. */
export function Button({
  variant = 'primary',
  size = 'default',
  type = 'button',
  icon,
  children,
  className,
  ...rest
}: ButtonProps): React.ReactElement {
  return (
    <button
      type={type}
      className={cn(styles['button'], styles[variant], size !== 'default' && styles[size], className)}
      {...rest}
    >
      {icon !== undefined && <Icon name={icon} size={size === 'large' ? 'medium' : 'small'} />}
      {children}
    </button>
  );
}
