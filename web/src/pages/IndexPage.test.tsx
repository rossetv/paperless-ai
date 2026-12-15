import { render, screen } from '@testing-library/react';
import { IndexPage } from './IndexPage';

vi.mock('../features/index/IndexScreen/IndexScreen', () => ({
  IndexScreen: () => <div data-testid="index-screen" />,
}));

describe('IndexPage', () => {
  it('holds the index screen in the one main landmark', () => {
    render(<IndexPage />);
    expect(screen.getByRole('main')).toContainElement(screen.getByTestId('index-screen'));
  });
});
