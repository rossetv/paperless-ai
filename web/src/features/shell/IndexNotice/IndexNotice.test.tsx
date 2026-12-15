import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { ApiError, Unauthenticated } from '../../../api/client';
import { IndexNotice } from './IndexNotice';

vi.mock('../../../api/hooks', () => ({ useIndexStatus: vi.fn() }));
import { useIndexStatus } from '../../../api/hooks';
const mockStatus = useIndexStatus as ReturnType<typeof vi.fn>;

function renderWith(result: object): void {
  mockStatus.mockReturnValue({ data: undefined, isError: false, error: null, ...result });
  render(
    <MemoryRouter>
      <IndexNotice />
    </MemoryRouter>,
  );
}

describe('IndexNotice', () => {
  it('says nothing while the index is healthy', () => {
    renderWith({ data: { health: 'ok', daemons: [] } });
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
  });

  it('says the index is offline when it is down, linking to the index page', () => {
    renderWith({ data: { health: 'down', daemons: [] } });
    expect(screen.getByRole('link', { name: 'Index offline' })).toHaveAttribute('href', '/index');
  });

  it('says some workers stopped when the index is degraded', () => {
    renderWith({ data: { health: 'degraded', daemons: [] } });
    expect(screen.getByRole('status')).toHaveTextContent('Some workers stopped');
  });

  it('says the status is unavailable when the server cannot give it', () => {
    renderWith({ isError: true, error: new ApiError(503, 'index unreadable') });
    expect(screen.getByRole('status')).toHaveTextContent('Index status unavailable');
  });

  it('stays quiet when the session has lapsed, since sign-in deals with that', () => {
    renderWith({ isError: true, error: new Unauthenticated() });
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
  });
});
