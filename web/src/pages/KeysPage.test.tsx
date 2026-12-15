import { render, screen } from '@testing-library/react';
import { KeysPage } from './KeysPage';

vi.mock('../features/access/APIKeysScreen/APIKeysScreen', () => ({
  APIKeysScreen: () => <div data-testid="keys-screen" />,
}));

describe('KeysPage', () => {
  it('holds the keys screen in the page\'s main landmark, with no nav of its own', () => {
    render(<KeysPage />);
    expect(screen.getByRole('main')).toContainElement(screen.getByTestId('keys-screen'));
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  });
});
