import { render, screen } from '@testing-library/react';
import { AccountPage } from './AccountPage';

vi.mock('../features/access/AccountScreen/AccountScreen', () => ({
  AccountScreen: () => <div data-testid="account-screen" />,
}));

describe('AccountPage', () => {
  it('holds the account screen in the page\'s main landmark', () => {
    render(<AccountPage />);
    expect(screen.getByRole('main')).toContainElement(screen.getByTestId('account-screen'));
  });
});
