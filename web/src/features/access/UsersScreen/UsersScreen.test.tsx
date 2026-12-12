import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { UseQueryResult } from '@tanstack/react-query';
import type { ApiKey, UsersResponse, User } from '../../../api/types';
import { UsersScreen } from './UsersScreen';

vi.mock('../../../api/hooks', () => ({ useUsers: vi.fn(), useApiKeys: vi.fn() }));
vi.mock('../../../hooks/useAuth', () => ({ useAuth: vi.fn() }));
// The drawer is a separate unit — stub it so this test is about the screen.
vi.mock('../UserEditDrawer/UserEditDrawer', () => ({
  UserEditDrawer: ({
    user,
    activeKeyCount,
    onClose,
  }: {
    user: User | null;
    activeKeyCount?: number;
    onClose: () => void;
  }) => (
    <div
      data-testid="user-drawer"
      data-mode={user === null ? 'create' : 'edit'}
      data-active-keys={activeKeyCount}
    >
      <button type="button" onClick={onClose}>
        close-drawer
      </button>
    </div>
  ),
}));

import { useApiKeys, useUsers } from '../../../api/hooks';
import { useAuth } from '../../../hooks/useAuth';
const mockUseUsers = useUsers as ReturnType<typeof vi.fn>;
const mockUseApiKeys = useApiKeys as ReturnType<typeof vi.fn>;
const mockUseAuth = useAuth as ReturnType<typeof vi.fn>;

const USERS: User[] = [
  {
    id: 1,
    username: 'alex.morgan',
    display_name: 'Alex Morgan',
    email: 'alex@home.lan',
    role: 'admin',
    status: 'active',
    created_at: '2024-09-12T00:00:00Z',
    last_login_at: '2026-05-22T00:00:00Z',
  },
  {
    id: 2,
    username: 'sam.patel',
    display_name: 'Sam Patel',
    email: 'sam@home.lan',
    role: 'member',
    status: 'active',
    created_at: '2025-01-01T00:00:00Z',
    last_login_at: '2026-05-19T00:00:00Z',
  },
  {
    id: 6,
    username: 'pat.kim',
    display_name: 'Pat Kim',
    email: 'pat@home.lan',
    role: 'member',
    status: 'suspended',
    created_at: '2025-02-01T00:00:00Z',
    last_login_at: '2026-04-20T00:00:00Z',
  },
];

function usersResult(
  overrides: Partial<UseQueryResult<UsersResponse, Error>>,
): UseQueryResult<UsersResponse, Error> {
  return {
    data: undefined,
    error: null,
    isLoading: false,
    isError: false,
    isSuccess: false,
    isPending: false,
    ...overrides,
  } as UseQueryResult<UsersResponse, Error>;
}

function renderScreen() {
  return render(
    <MemoryRouter initialEntries={['/settings/users']}>
      <UsersScreen />
    </MemoryRouter>,
  );
}

function aKey(overrides: Partial<ApiKey>): ApiKey {
  return {
    id: 1,
    name: 'ci',
    key_prefix: 'sk-pls-abcd',
    scopes: ['api'],
    owner_id: 2,
    owner_name: 'sam.patel',
    created_at: '2026-01-01T00:00:00Z',
    expires_at: null,
    last_used_at: null,
    revoked_at: null,
    request_count: 0,
    ...overrides,
  };
}

beforeEach(() => {
  mockUseApiKeys.mockReturnValue({ data: { keys: [] } });
  mockUseAuth.mockReturnValue({
    user: USERS[0],
    role: 'admin',
    isAuthenticated: true,
    isLoading: false,
  });
});

describe('UsersScreen', () => {
  it('shows a loading status while users are loading', () => {
    mockUseUsers.mockReturnValue(usersResult({ isLoading: true, isPending: true }));
    renderScreen();
    expect(screen.getByRole('status')).toBeInTheDocument();
  });

  it('shows an error message when the users query fails', () => {
    mockUseUsers.mockReturnValue(
      usersResult({ isError: true, error: new Error('nope') }),
    );
    renderScreen();
    expect(screen.getByText(/could not load users/i)).toBeInTheDocument();
  });

  it('keeps the loaded users when a background refetch fails', () => {
    mockUseUsers.mockReturnValue(
      usersResult({ isError: true, error: new Error('nope'), data: { users: USERS } }),
    );
    renderScreen();
    expect(screen.queryByText(/could not load users/i)).not.toBeInTheDocument();
    expect(screen.getByText('total accounts')).toBeInTheDocument();
  });

  it('renders the Users page title', () => {
    mockUseUsers.mockReturnValue(usersResult({ isSuccess: true, data: { users: USERS } }));
    renderScreen();
    expect(screen.getByRole('heading', { level: 1, name: 'Users' })).toBeInTheDocument();
  });

  it('names the actions column for screen readers', () => {
    mockUseUsers.mockReturnValue(usersResult({ isSuccess: true, data: { users: USERS } }));
    renderScreen();
    expect(screen.getByRole('columnheader', { name: 'Actions' })).toBeInTheDocument();
  });

  it('renders a table row for each user', () => {
    mockUseUsers.mockReturnValue(usersResult({ isSuccess: true, data: { users: USERS } }));
    renderScreen();
    expect(screen.getByText('Alex Morgan')).toBeInTheDocument();
    expect(screen.getByText('Sam Patel')).toBeInTheDocument();
    expect(screen.getByText('Pat Kim')).toBeInTheDocument();
  });

  it('shows the total-accounts stat', () => {
    mockUseUsers.mockReturnValue(usersResult({ isSuccess: true, data: { users: USERS } }));
    renderScreen();
    expect(screen.getByText('total accounts')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
  });

  it('marks the current user with a "You" indicator', () => {
    mockUseUsers.mockReturnValue(usersResult({ isSuccess: true, data: { users: USERS } }));
    renderScreen();
    expect(screen.getByText('You')).toBeInTheDocument();
  });

  it('renders the user initials in the row', () => {
    mockUseUsers.mockReturnValue(usersResult({ isSuccess: true, data: { users: USERS } }));
    renderScreen();
    // "Alex Morgan" -> "AM"
    expect(screen.getByText('AM')).toBeInTheDocument();
  });

  it('filters the table by the search box', async () => {
    mockUseUsers.mockReturnValue(usersResult({ isSuccess: true, data: { users: USERS } }));
    renderScreen();
    await userEvent.type(screen.getByPlaceholderText(/search users/i), 'pat');
    expect(screen.getByText('Pat Kim')).toBeInTheDocument();
    expect(screen.queryByText('Alex Morgan')).not.toBeInTheDocument();
  });

  it('opens the create drawer when "Add user" is clicked', async () => {
    mockUseUsers.mockReturnValue(usersResult({ isSuccess: true, data: { users: USERS } }));
    renderScreen();
    await userEvent.click(screen.getByRole('button', { name: /add user/i }));
    const drawer = screen.getByTestId('user-drawer');
    expect(drawer).toHaveAttribute('data-mode', 'create');
  });

  it("tells the edit drawer how many of that user's keys are still active", async () => {
    mockUseUsers.mockReturnValue(usersResult({ isSuccess: true, data: { users: USERS } }));
    mockUseApiKeys.mockReturnValue({
      data: {
        keys: [
          aKey({ id: 1 }),
          aKey({ id: 2, expires_at: '2999-01-01T00:00:00Z' }),
          aKey({ id: 3, revoked_at: '2026-02-01T00:00:00Z' }),
          aKey({ id: 4, expires_at: '2020-01-01T00:00:00Z' }),
          aKey({ id: 5, owner_id: 1 }),
        ],
      },
    });
    renderScreen();
    const samRow = screen.getByText('Sam Patel').closest('tr') as HTMLElement;
    await userEvent.click(within(samRow).getByRole('button', { name: /edit/i }));
    expect(screen.getByTestId('user-drawer')).toHaveAttribute('data-active-keys', '2');
  });

  it('passes no key count to the edit drawer until the keys have loaded', async () => {
    mockUseUsers.mockReturnValue(usersResult({ isSuccess: true, data: { users: USERS } }));
    mockUseApiKeys.mockReturnValue({ data: undefined });
    renderScreen();
    const samRow = screen.getByText('Sam Patel').closest('tr') as HTMLElement;
    await userEvent.click(within(samRow).getByRole('button', { name: /edit/i }));
    expect(screen.getByTestId('user-drawer')).not.toHaveAttribute('data-active-keys');
  });

  it('opens the edit drawer when a row Edit is clicked', async () => {
    mockUseUsers.mockReturnValue(usersResult({ isSuccess: true, data: { users: USERS } }));
    renderScreen();
    const samRow = screen.getByText('Sam Patel').closest('tr') as HTMLElement;
    await userEvent.click(within(samRow).getByRole('button', { name: /edit/i }));
    expect(screen.getByTestId('user-drawer')).toHaveAttribute('data-mode', 'edit');
  });

  it('closes the drawer when the drawer asks to close', async () => {
    mockUseUsers.mockReturnValue(usersResult({ isSuccess: true, data: { users: USERS } }));
    renderScreen();
    await userEvent.click(screen.getByRole('button', { name: /add user/i }));
    await userEvent.click(screen.getByRole('button', { name: 'close-drawer' }));
    await waitFor(() =>
      expect(screen.queryByTestId('user-drawer')).not.toBeInTheDocument(),
    );
  });

  it('renders an empty message when there are no users', () => {
    mockUseUsers.mockReturnValue(usersResult({ isSuccess: true, data: { users: [] } }));
    renderScreen();
    expect(screen.getByText(/no users/i)).toBeInTheDocument();
  });
});
