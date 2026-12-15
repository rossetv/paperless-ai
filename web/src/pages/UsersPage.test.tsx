import { render, screen } from '@testing-library/react';
import { UsersPage } from './UsersPage';

vi.mock('../features/access/UsersScreen/UsersScreen', () => ({
  UsersScreen: () => <div data-testid="users-screen" />,
}));

describe('UsersPage', () => {
  it('holds the users screen in the page\'s main landmark, with no nav of its own', () => {
    render(<UsersPage />);
    expect(screen.getByRole('main')).toContainElement(screen.getByTestId('users-screen'));
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  });
});
