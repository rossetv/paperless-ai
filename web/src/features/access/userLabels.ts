import type { User } from '../../api/types';

export const ROLE_LABELS: Record<User['role'], string> = {
  admin: 'Admin',
  member: 'Member',
  readonly: 'Read-only',
};

/** The name to show for someone: their display name, else their username. */
export function userLabel(user: Pick<User, 'display_name' | 'username'>): string {
  const name = user.display_name?.trim();
  return name === undefined || name === '' ? user.username : name;
}
