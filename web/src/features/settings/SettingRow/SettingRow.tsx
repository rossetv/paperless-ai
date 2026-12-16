import React from 'react';
import { cn } from '../../../lib/cn';
import { Icon } from '../../../components/primitives/Icon/Icon';
import styles from './SettingRow.module.css';

export interface SettingRowProps {
  label: string;
  /** What the setting does, under the control. */
  hint?: React.ReactNode;
  /**
   * The control's id: the label then focuses it. Omit for a control that is not one labellable
   * element (a segmented group, a button cluster); the label is then plain text.
   */
  controlId?: string | undefined;
  /** The value shown is the coded default. */
  isDefault?: boolean;
  /** Saving a change here rebuilds the search index. */
  requiresReindex?: boolean;
  /** A switch sits at the row's end on a phone instead of under the label. */
  inline?: boolean;
  /** The control runs the row's full width under its label, for one that needs the room. */
  wide?: boolean;
  /** The settings keys the row edits, space-separated, so each key's home can be found. */
  keys?: string | undefined;
  children: React.ReactNode;
}

/** One setting in a group card: the label on the left, the control and its hint on the right. */
export function SettingRow({
  label,
  hint,
  controlId,
  isDefault = false,
  requiresReindex = false,
  inline = false,
  wide = false,
  keys,
  children,
}: SettingRowProps): React.ReactElement {
  const hasHint = hint !== undefined && hint !== '';
  return (
    <div className={cn(styles['row'], inline && styles['inline'], wide && styles['wide'], !hasHint && styles['bare'])} data-keys={keys}>
      <div className={styles['head']}>
        {controlId !== undefined ? (
          <label htmlFor={controlId} className={styles['label']}>
            {label}
          </label>
        ) : (
          <span className={styles['label']}>{label}</span>
        )}
        {(isDefault || requiresReindex) && (
          <span className={styles['marks']}>
            {requiresReindex && (
              <span className={styles['reindex']}>
                <Icon name="arrows-rotate" size="small" />
                Re-indexes on save
              </span>
            )}
            {isDefault && <span className={styles['default']}>Default</span>}
          </span>
        )}
      </div>
      <div className={styles['control']}>{children}</div>
      {hasHint && <p className={styles['hint']}>{hint}</p>}
    </div>
  );
}
