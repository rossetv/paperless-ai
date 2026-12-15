import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { vi } from 'vitest';
import { LibraryPage } from './LibraryPage';

// The screen drives api hooks; a marker is enough to see the page holds it in its main landmark.
vi.mock('../features/library/LibraryScreen/LibraryScreen', () => ({
  LibraryScreen: () => <div data-testid="library-screen" />,
}));

describe('LibraryPage', () => {
  it('holds the library screen in the page\'s main landmark', () => {
    render(
      <MemoryRouter>
        <LibraryPage />
      </MemoryRouter>,
    );
    expect(screen.getByRole('main')).toContainElement(screen.getByTestId('library-screen'));
  });
});
