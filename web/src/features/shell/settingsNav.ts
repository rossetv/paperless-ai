/** The places under Settings, in the groups the sidebar and the phone's list show them in. */

export interface SettingsPlace {
  to: string;
  label: string;
}

export interface SettingsPlaceGroup {
  /** No title for the group at the top. */
  title: string | null;
  places: SettingsPlace[];
}

export const SETTINGS_ROOT = '/settings';

export const SETTINGS_PLACES: readonly SettingsPlaceGroup[] = [
  { title: null, places: [{ to: SETTINGS_ROOT, label: 'Overview' }] },
  {
    title: 'Connections',
    places: [
      { to: '/settings/paperless', label: 'Paperless' },
      { to: '/settings/ai', label: 'AI' },
    ],
  },
  {
    title: 'Documents',
    places: [
      { to: '/settings/reading', label: 'Reading scans' },
      { to: '/settings/sorting', label: 'Sorting and tagging' },
      { to: '/settings/search', label: 'Search and answers' },
    ],
  },
  {
    title: 'People',
    places: [
      { to: '/settings/account', label: 'Your account' },
      { to: '/settings/users', label: 'Users' },
      { to: '/settings/keys', label: 'API keys' },
    ],
  },
  {
    title: 'System',
    places: [
      { to: '/index', label: 'Index' },
      { to: '/settings/system', label: 'System' },
    ],
  },
];
