import React from 'react';
import { Segmented } from '../../../components/primitives/Segmented/Segmented';
import type { User } from '../../../api/types';
import { cn } from '../../../lib/cn';
import { ROLE_LABELS } from '../userLabels';
import access from '../access.module.css';
import styles from './UserSheets.module.css';

export type Role = User['role'];

const ROLES: Role[] = ['member', 'admin', 'readonly'];

const ROLE_HINTS: Record<Role, string> = {
  admin: 'Can also manage settings, users and API keys.',
  member: 'Can ask, browse and make changes to documents.',
  readonly: 'Can ask and browse, but not change anything.',
};

/** Who someone is allowed to be: a choice of role with a line on what it allows. */
export function RoleField({
  value,
  onChange,
  disabled = false,
}: {
  value: Role;
  onChange: (role: Role) => void;
  disabled?: boolean;
}): React.ReactElement {
  return (
    <div className={access['field-group']}>
      <span className={access['field-label']}>Role</span>
      <Segmented
        label="Role"
        value={value}
        disabled={disabled}
        options={ROLES.map((role) => ({ value: role, label: ROLE_LABELS[role] }))}
        onChange={(next) => onChange(next as Role)}
        className={cn(styles['segmented'])}
      />
      <span className={styles['hint']}>{ROLE_HINTS[value]}</span>
    </div>
  );
}
