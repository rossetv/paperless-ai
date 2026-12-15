import React from 'react';
import { NavLink } from 'react-router-dom';
import { useAuth } from '../../../hooks/useAuth';
import { cn } from '../../../lib/cn';
import styles from './AdminNav.module.css';

const SECTIONS = [
  { to: '/settings', label: 'Connections' },
  { to: '/settings/users', label: 'Users' },
  { to: '/settings/keys', label: 'API keys' },
  { to: '/index', label: 'Indexing' },
  { to: '/settings/advanced', label: 'Advanced' },
] as const;

/**
 * The sections under the Admin tab, for the top of each admin screen's column.
 * A row above the column; on a wide screen it stands in the margin beside it.
 * Renders nothing for anyone but an admin.
 */
export function AdminNav({ className }: { className?: string | undefined }): React.ReactElement | null {
  const { role } = useAuth();
  if (role !== 'admin') return null;
  return (
    <nav aria-label="Admin sections" className={cn(styles['nav'], className)}>
      {SECTIONS.map((section) => (
        <NavLink
          key={section.to}
          to={section.to}
          end
          className={({ isActive }) => cn(styles['link'], isActive && styles['on'])}
        >
          {section.label}
        </NavLink>
      ))}
    </nav>
  );
}
