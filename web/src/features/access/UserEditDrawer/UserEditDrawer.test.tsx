import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { UseMutationResult } from '@tanstack/react-query';
import type { UserResponse } from '../../../api/types';
import { ApiError } from '../../../api/client';
import { UserEditDrawer } from './UserEditDrawer';

vi.mock('../../../api/hooks', () => ({
  useCreateUser: vi.fn(),
  useUpdateUser: vi.fn(),
  useDeleteUser: vi.fn(),
}));

import { useCreateUser, useUpdateUser, useDeleteUser } from '../../../api/hooks';
const mockCreate = useCreateUser as ReturnType<typeof vi.fn>;
const mockUpdate = useUpdateUser as ReturnType<typeof vi.fn>;
const mockDelete = useDeleteUser as ReturnType<typeof vi.fn>;

const SAMPLE_USER = {
  id: 2,
  username: 'sam.patel',
  display_name: 'Sam Patel',
  email: 'sam@home.lan',
  role: 'member' as const,
  status: 'active' as const,
  created_at: '2026-01-01T00:00:00Z',
  last_login_at: '2026-05-20T00:00:00Z',
};

// A generic mutation stub. `mutateAsync` is the call the drawer awaits.
function stubMutation<TData, TVars>(
  mutateAsync: (vars: TVars) => Promise<TData>,
  overrides: Partial<UseMutationResult<TData, Error, TVars>> = {},
): UseMutationResult<TData, Error, TVars> {
  return {
    mutate: vi.fn(),
    mutateAsync: vi.fn(mutateAsync),
    data: undefined,
    error: null,
    isPending: false,
    isSuccess: false,
    isError: false,
    isIdle: true,
    status: 'idle',
    reset: vi.fn(),
    context: undefined,
    failureCount: 0,
    failureReason: null,
    isPaused: false,
    submittedAt: 0,
    variables: undefined,
    ...overrides,
  } as UseMutationResult<TData, Error, TVars>;
}

const okUser: UserResponse = { user: SAMPLE_USER };

afterEach(() => {
  vi.useRealTimers();
});

beforeEach(() => {
  mockCreate.mockReturnValue(stubMutation(async () => okUser));
  mockUpdate.mockReturnValue(stubMutation(async () => okUser));
  mockDelete.mockReturnValue(stubMutation(async () => undefined));
});

describe('UserEditDrawer — create mode', () => {
  it('renders a create-titled dialog when user is null', () => {
    render(<UserEditDrawer user={null} isSelf={false} onClose={vi.fn()} />);
    expect(screen.getByRole('dialog', { name: /add user/i })).toBeInTheDocument();
  });

  it('shows an editable username field in create mode', () => {
    render(<UserEditDrawer user={null} isSelf={false} onClose={vi.fn()} />);
    expect(screen.getByLabelText(/username/i)).not.toBeDisabled();
  });

  it('rejects a too-short username on submit', async () => {
    render(<UserEditDrawer user={null} isSelf={false} onClose={vi.fn()} />);
    // Wait for the Modal focus-trap rAF to settle before driving the keyboard.
    await waitFor(() => expect(document.activeElement).not.toBe(document.body));
    await userEvent.type(screen.getByLabelText(/username/i), 'ab');
    await userEvent.type(screen.getByLabelText(/^new password/i), 'password-valid1');
    await userEvent.type(screen.getByLabelText(/confirm password/i), 'password-valid1');
    await userEvent.click(screen.getByRole('button', { name: /create user/i }));
    // The canonical validateUsername message (shared with the auth screens).
    expect(
      screen.getByText(/username must be between 3 and 64 characters/i),
    ).toBeInTheDocument();
  });

  it('rejects a short password on submit', async () => {
    render(<UserEditDrawer user={null} isSelf={false} onClose={vi.fn()} />);
    await waitFor(() => expect(document.activeElement).not.toBe(document.body));
    await userEvent.type(screen.getByLabelText(/username/i), 'sam.patel');
    await userEvent.type(screen.getByLabelText(/^new password/i), 'tooshort123');
    await userEvent.type(screen.getByLabelText(/confirm password/i), 'tooshort123');
    await userEvent.click(screen.getByRole('button', { name: /create user/i }));
    expect(screen.getByText(/at least 12 characters/i)).toBeInTheDocument();
  });

  it('rejects mismatched passwords on submit', async () => {
    render(<UserEditDrawer user={null} isSelf={false} onClose={vi.fn()} />);
    await waitFor(() => expect(document.activeElement).not.toBe(document.body));
    await userEvent.type(screen.getByLabelText(/username/i), 'sam.patel');
    await userEvent.type(screen.getByLabelText(/^new password/i), 'password-alpha1');
    await userEvent.type(screen.getByLabelText(/confirm password/i), 'password-beta2');
    await userEvent.click(screen.getByRole('button', { name: /create user/i }));
    expect(screen.getByText(/passwords do not match/i)).toBeInTheDocument();
  });

  it('calls createUser and closes on a valid submit', async () => {
    const onClose = vi.fn();
    const mutateAsync = vi.fn().mockResolvedValue(okUser);
    mockCreate.mockReturnValue(stubMutation(mutateAsync));
    render(<UserEditDrawer user={null} isSelf={false} onClose={onClose} />);
    await waitFor(() => expect(document.activeElement).not.toBe(document.body));
    await userEvent.type(screen.getByLabelText(/username/i), 'sam.patel');
    await userEvent.type(screen.getByLabelText(/display name/i), 'Sam Patel');
    await userEvent.type(screen.getByLabelText(/^new password/i), 'password-valid1');
    await userEvent.type(screen.getByLabelText(/confirm password/i), 'password-valid1');
    await userEvent.click(screen.getByRole('button', { name: /create user/i }));
    await waitFor(() => expect(mutateAsync).toHaveBeenCalledTimes(1));
    expect(mutateAsync.mock.calls[0]?.[0]).toMatchObject({
      username: 'sam.patel',
      password: 'password-valid1',
      role: 'member',
    });
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });
});

describe('UserEditDrawer — edit mode', () => {
  it('renders an edit-titled dialog and a read-only username', () => {
    render(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />);
    expect(screen.getByRole('dialog', { name: /edit/i })).toBeInTheDocument();
    expect(screen.getByLabelText(/username/i)).toBeDisabled();
  });

  it('pre-fills the display name and email', () => {
    render(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />);
    expect(screen.getByLabelText(/display name/i)).toHaveValue('Sam Patel');
    expect(screen.getByLabelText(/email/i)).toHaveValue('sam@home.lan');
  });

  it('submits only changed fields via updateUser', async () => {
    const mutateAsync = vi.fn().mockResolvedValue(okUser);
    mockUpdate.mockReturnValue(stubMutation(mutateAsync));
    render(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />);
    await waitFor(() => expect(document.activeElement).not.toBe(document.body));
    const name = screen.getByLabelText(/display name/i);
    await userEvent.clear(name);
    await userEvent.type(name, 'Samuel Patel');
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    await waitFor(() => expect(mutateAsync).toHaveBeenCalledTimes(1));
    expect(mutateAsync.mock.calls[0]?.[0]).toEqual({
      id: 2,
      body: { display_name: 'Samuel Patel' },
    });
  });

  it('keeps the password unset when the field is left empty', async () => {
    const mutateAsync = vi.fn().mockResolvedValue(okUser);
    mockUpdate.mockReturnValue(stubMutation(mutateAsync));
    render(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />);
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    await waitFor(() => expect(mutateAsync).toHaveBeenCalled());
    expect(mutateAsync.mock.calls[0]?.[0].body).not.toHaveProperty('password');
  });

  describe('revoking API keys on a password reset', () => {
    const KEY_LABEL = /also revoke this user's api keys \(3 active\)/i;

    async function enterNewPassword(): Promise<void> {
      await userEvent.type(screen.getByLabelText(/new password/i), 'a-brand-new-password');
      await userEvent.type(screen.getByLabelText(/confirm password/i), 'a-brand-new-password');
    }

    it('offers the tick-box, with the active key count, only once a new password is typed', async () => {
      render(
        <UserEditDrawer user={SAMPLE_USER} isSelf={false} activeKeyCount={3} onClose={vi.fn()} />,
      );
      expect(screen.queryByLabelText(KEY_LABEL)).not.toBeInTheDocument();
      await enterNewPassword();
      expect(screen.getByLabelText(KEY_LABEL)).toBeInTheDocument();
    });

    it('shows no key count until the count is known, and "0 active" once it is loaded as zero', async () => {
      const { rerender } = render(
        <UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />,
      );
      await enterNewPassword();
      expect(screen.getByLabelText(/revoke this user's api keys/i)).toBeInTheDocument();
      expect(screen.queryByText(/active\)/)).not.toBeInTheDocument();
      rerender(
        <UserEditDrawer user={SAMPLE_USER} isSelf={false} activeKeyCount={0} onClose={vi.fn()} />,
      );
      expect(screen.getByText(/\(0 active\)/)).toBeInTheDocument();
    });

    it("is ticked by default for someone else's account and sends the revoke flag", async () => {
      const mutateAsync = vi.fn().mockResolvedValue(okUser);
      mockUpdate.mockReturnValue(stubMutation(mutateAsync));
      render(
        <UserEditDrawer user={SAMPLE_USER} isSelf={false} activeKeyCount={3} onClose={vi.fn()} />,
      );
      await enterNewPassword();
      expect(screen.getByLabelText(KEY_LABEL)).toBeChecked();
      await userEvent.click(screen.getByRole('button', { name: /^save/i }));
      await waitFor(() => expect(mutateAsync).toHaveBeenCalled());
      expect(mutateAsync.mock.calls[0]?.[0].body).toEqual({
        password: 'a-brand-new-password',
        revoke_api_keys: true,
      });
    });

    it('is unticked when editing yourself and leaves the flag out', async () => {
      const mutateAsync = vi.fn().mockResolvedValue(okUser);
      mockUpdate.mockReturnValue(stubMutation(mutateAsync));
      render(<UserEditDrawer user={SAMPLE_USER} isSelf activeKeyCount={3} onClose={vi.fn()} />);
      await enterNewPassword();
      expect(screen.getByLabelText(KEY_LABEL)).not.toBeChecked();
      await userEvent.click(screen.getByRole('button', { name: /^save/i }));
      await waitFor(() => expect(mutateAsync).toHaveBeenCalled());
      expect(mutateAsync.mock.calls[0]?.[0].body).toEqual({
        password: 'a-brand-new-password',
      });
    });

    it('leaves the flag out when the box is unticked', async () => {
      const mutateAsync = vi.fn().mockResolvedValue(okUser);
      mockUpdate.mockReturnValue(stubMutation(mutateAsync));
      render(
        <UserEditDrawer user={SAMPLE_USER} isSelf={false} activeKeyCount={3} onClose={vi.fn()} />,
      );
      await enterNewPassword();
      await userEvent.click(screen.getByLabelText(KEY_LABEL));
      await userEvent.click(screen.getByRole('button', { name: /^save/i }));
      await waitFor(() => expect(mutateAsync).toHaveBeenCalled());
      expect(mutateAsync.mock.calls[0]?.[0].body).not.toHaveProperty('revoke_api_keys');
    });
  });

  it('calls deleteUser when delete is confirmed', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const mutateAsync = vi.fn().mockResolvedValue(undefined);
    mockDelete.mockReturnValue(stubMutation(mutateAsync));
    const onClose = vi.fn();
    render(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={onClose} />);
    await userEvent.click(screen.getByRole('button', { name: /delete account/i }));
    await act(() => vi.advanceTimersByTimeAsync(700));
    // a confirm step appears — confirm it
    await userEvent.click(screen.getByRole('button', { name: /^confirm delete/i }));
    await waitFor(() => expect(mutateAsync).toHaveBeenCalledWith(2));
  });

  it('keeps focus on Confirm delete while the delete is pending', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const mutateAsync = vi.fn(() => new Promise<undefined>(() => {}));
    mockDelete.mockReturnValue(stubMutation(mutateAsync));
    const { rerender } = render(
      <UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />,
    );
    await userEvent.click(screen.getByRole('button', { name: /delete account/i }));
    await act(() => vi.advanceTimersByTimeAsync(700));
    await userEvent.click(screen.getByRole('button', { name: /^confirm delete/i }));
    mockDelete.mockReturnValue(stubMutation(mutateAsync, { isPending: true }));
    rerender(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />);
    const confirmButton = screen.getByRole('button', { name: /^confirm delete/i });
    expect(confirmButton).not.toBeDisabled();
    expect(confirmButton).toHaveFocus();
    expect(confirmButton.closest('[aria-busy="true"]')).not.toBeNull();
    expect(confirmButton.className).toMatch(/pending/);
    await userEvent.click(confirmButton);
    expect(mutateAsync).toHaveBeenCalledTimes(1);
  });

  it('keeps focus on Save while the save is pending and does not submit twice', async () => {
    const mutateAsync = vi.fn(() => new Promise<UserResponse>(() => {}));
    mockUpdate.mockReturnValue(stubMutation(mutateAsync));
    const { rerender } = render(
      <UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />,
    );
    await userEvent.type(screen.getByLabelText('Display name'), 'x');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    mockUpdate.mockReturnValue(stubMutation(mutateAsync, { isPending: true }));
    rerender(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />);
    const save = screen.getByRole('button', { name: 'Save' });
    expect(save).not.toBeDisabled();
    expect(save).toHaveFocus();
    expect(save.closest('[aria-busy="true"]')).not.toBeNull();
    expect(save.className).toMatch(/pending/);
    await userEvent.click(save);
    expect(mutateAsync).toHaveBeenCalledTimes(1);
  });

  it('does not suspend twice while a save is already running', async () => {
    const mutateAsync = vi.fn(() => new Promise<UserResponse>(() => {}));
    mockUpdate.mockReturnValue(stubMutation(mutateAsync));
    const { rerender } = render(
      <UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />,
    );
    await userEvent.click(screen.getByRole('button', { name: 'Suspend' }));
    mockUpdate.mockReturnValue(stubMutation(mutateAsync, { isPending: true }));
    rerender(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />);
    await userEvent.click(screen.getByRole('button', { name: 'Suspend' }));
    expect(mutateAsync).toHaveBeenCalledTimes(1);
  });

  it('disables delete and suspend for one\'s own account', () => {
    render(<UserEditDrawer user={SAMPLE_USER} isSelf onClose={vi.fn()} />);
    expect(screen.getByRole('button', { name: /delete account/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /suspend/i })).toBeDisabled();
  });

  it('explains why delete and suspend are disabled for one\'s own account', () => {
    render(<UserEditDrawer user={SAMPLE_USER} isSelf onClose={vi.fn()} />);
    const help = screen.getByText(/can't suspend or delete your own account/i);
    const description = help.textContent ?? '';
    expect(screen.getByRole('button', { name: /suspend/i })).toHaveAccessibleDescription(description);
    expect(screen.getByRole('button', { name: /delete account/i })).toHaveAccessibleDescription(
      description,
    );
  });

  it('shows no such explanation for another account', () => {
    render(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />);
    expect(screen.queryByText(/your own account/i)).not.toBeInTheDocument();
  });

  it('surfaces a server error message when the mutation rejects', async () => {
    const mutateAsync = vi.fn().mockRejectedValue(new Error('boom'));
    mockUpdate.mockReturnValue(stubMutation(mutateAsync));
    render(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />);
    await waitFor(() => expect(document.activeElement).not.toBe(document.body));
    const name = screen.getByLabelText(/display name/i);
    await userEvent.clear(name);
    await userEvent.type(name, 'Changed');
    await userEvent.click(screen.getByRole('button', { name: /^save/i }));
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(/could not save/i),
    );
  });

  it('shows the server message when a username is taken', async () => {
    const mutateAsync = vi
      .fn()
      .mockRejectedValue(new ApiError(409, undefined, 'That username is already taken.'));
    mockCreate.mockReturnValue(stubMutation(mutateAsync));
    render(<UserEditDrawer user={null} isSelf={false} onClose={vi.fn()} />);
    await waitFor(() => expect(document.activeElement).not.toBe(document.body));
    await userEvent.type(screen.getByLabelText(/^username/i), 'sam.patel');
    await userEvent.type(screen.getByLabelText(/^new password/i), 'a-long-enough-pass1');
    await userEvent.type(screen.getByLabelText(/confirm password/i), 'a-long-enough-pass1');
    await userEvent.click(screen.getByRole('button', { name: /create user/i }));
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('That username is already taken.'),
    );
  });

  it('shows the server message when a delete is refused and keeps the fallback otherwise', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mockDelete.mockReturnValue(
      stubMutation(async () => {
        throw new ApiError(409, undefined, 'The last admin cannot be deleted.');
      }),
    );
    const { unmount } = render(
      <UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />,
    );
    await userEvent.click(screen.getByRole('button', { name: /delete account/i }));
    await act(() => vi.advanceTimersByTimeAsync(700));
    await userEvent.click(screen.getByRole('button', { name: /confirm delete/i }));
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('The last admin cannot be deleted.'),
    );
    unmount();

    mockDelete.mockReturnValue(
      stubMutation(async () => {
        throw new ApiError(500);
      }),
    );
    render(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />);
    await userEvent.click(screen.getByRole('button', { name: /delete account/i }));
    await act(() => vi.advanceTimersByTimeAsync(700));
    await userEvent.click(screen.getByRole('button', { name: /confirm delete/i }));
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(/could not delete/i),
    );
  });

  describe('arming delete', () => {
    beforeEach(() => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
    });

    it('names the account on the armed button', async () => {
      render(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />);
      await userEvent.click(screen.getByRole('button', { name: /delete account/i }));
      expect(screen.getByRole('button', { name: 'Confirm delete sam.patel' })).toBeInTheDocument();
    });

    it('ignores a confirm tap that follows the arming tap immediately', async () => {
      // Only Date is frozen, so the guard does not depend on how fast the test runs.
      vi.useRealTimers();
      vi.useFakeTimers({ toFake: ['Date'] });
      const mutateAsync = vi.fn().mockResolvedValue(undefined);
      mockDelete.mockReturnValue(stubMutation(mutateAsync));
      render(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />);
      await userEvent.click(screen.getByRole('button', { name: /delete account/i }));
      await userEvent.click(screen.getByRole('button', { name: /confirm delete/i }));
      expect(mutateAsync).not.toHaveBeenCalled();
      vi.setSystemTime(Date.now() + 700);
      await userEvent.click(screen.getByRole('button', { name: /confirm delete/i }));
      expect(mutateAsync).toHaveBeenCalledWith(2);
    });

    it('closes the drawer only on the second Escape while delete is armed', async () => {
      const onClose = vi.fn();
      render(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={onClose} />);
      await userEvent.click(screen.getByRole('button', { name: /delete account/i }));
      await userEvent.keyboard('{Escape}');
      expect(screen.getByRole('button', { name: /delete account/i })).toBeInTheDocument();
      expect(onClose).not.toHaveBeenCalled();
      await userEvent.keyboard('{Escape}');
      expect(onClose).toHaveBeenCalledTimes(1);
    });

    it('disarms after a few seconds', async () => {
      render(<UserEditDrawer user={SAMPLE_USER} isSelf={false} onClose={vi.fn()} />);
      await userEvent.click(screen.getByRole('button', { name: /delete account/i }));
      await act(() => vi.advanceTimersByTimeAsync(5000));
      expect(screen.getByRole('button', { name: /delete account/i })).toBeInTheDocument();
    });
  });
});
