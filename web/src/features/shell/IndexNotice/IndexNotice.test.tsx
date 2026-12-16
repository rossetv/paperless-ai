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

  it('offers a one-word form for a middle-width window and keeps the full words as the name', () => {
    renderWith({ data: { health: 'down', daemons: [] } });
    const link = screen.getByRole('link', { name: 'Index offline' });
    expect(link).toHaveTextContent('Offline');
    expect(screen.getByText('Offline')).toHaveAttribute('aria-hidden', 'true');
  });

  it('gives the link the full words as a title, for a pointer that finds only a dot', () => {
    renderWith({ data: { health: 'down', daemons: [] } });
    expect(screen.getByRole('link', { name: 'Index offline' })).toHaveAttribute('title', 'Index offline');
  });

  it('titles a rebuild with its progress in full', () => {
    renderWith({ data: { health: 'ok', daemons: [], rebuilding: '2026-12-15T09:00:00Z', sync_progress: { done: 420, total: 1000 } } });
    expect(screen.getByRole('link', { name: /Rebuilding index/ })).toHaveAttribute('title', 'Rebuilding index 42%');
  });

  it('says some workers stopped when the index is degraded', () => {
    renderWith({ data: { health: 'degraded', daemons: [] } });
    expect(screen.getByRole('status')).toHaveTextContent('Some workers stopped');
  });

  it('says what the workers wait for when none has stopped', () => {
    renderWith({
      data: {
        health: 'degraded',
        daemons: [
          { name: 'ocr', state: 'running', detail: 'retrying after error: Paperless is not answering', processed_count: 1, last_heartbeat: new Date().toISOString(), waiting: 'retrying' },
        ],
      },
    });
    expect(screen.getByRole('status')).toHaveTextContent('Waiting for Paperless');
    expect(screen.getByRole('link').querySelector('span')?.className).toMatch(/busy/);
  });

  it('does not count a worker that has never reported as stopped', () => {
    const daemon = (name: string, state: string, last_heartbeat: string) => ({
      name,
      state,
      detail: state === 'stopped' ? 'no heartbeat recorded' : 'serving search requests',
      processed_count: 0,
      last_heartbeat,
    });
    renderWith({
      data: {
        health: 'degraded',
        daemons: [
          daemon('indexer', 'stopped', '1970-01-01T00:00:00+00:00'),
          daemon('search', 'running', new Date().toISOString()),
        ],
      },
    });
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
  });

  it('still says some workers stopped when one that had reported has gone quiet', () => {
    renderWith({
      data: {
        health: 'degraded',
        daemons: [
          { name: 'indexer', state: 'stopped', detail: 'idle', processed_count: 3, last_heartbeat: '2026-12-01T08:00:00+00:00' },
          { name: 'search', state: 'running', detail: 'serving search requests', processed_count: 0, last_heartbeat: new Date().toISOString() },
        ],
      },
    });
    expect(screen.getByRole('status')).toHaveTextContent('Some workers stopped');
  });

  it('says the index is being rebuilt, with how far it has got, on every screen', () => {
    renderWith({ data: { health: 'ok', daemons: [], rebuilding: '2026-12-15T09:00:00Z', sync_progress: { done: 420, total: 1000 } } });
    const link = screen.getByRole('link', { name: 'Rebuilding index 42%' });
    expect(link).toHaveAttribute('href', '/index');
  });

  it('says the index is being rebuilt before the rebuild has counted what is left', () => {
    renderWith({ data: { health: 'ok', daemons: [], rebuilding: '2026-12-15T09:00:00Z', sync_progress: { done: 0, total: null } } });
    expect(screen.getByRole('link', { name: 'Rebuilding index' })).toBeInTheDocument();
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
