import { render, screen } from '@testing-library/react';
import { SyncHistory } from './SyncHistory';

describe('SyncHistory', () => {
  it('dates and times a finished rebuild by when the archive was read again', () => {
    const cycles = [
      { id: 9, kind: 'sync', started_at: '2026-12-15T09:00:02Z', finished_at: '2026-12-15T09:40:00Z', ok: true, summary: { indexed: 2412 }, detail: '' },
      { id: 8, kind: 'rebuild', started_at: '2026-12-15T09:00:00Z', finished_at: '2026-12-15T09:00:01Z', ok: true, summary: { rebuilt: 1 }, detail: '' },
    ];
    render(<SyncHistory cycles={cycles} />);
    const row = screen.getByText('Index rebuilt').closest('li') as HTMLElement;
    expect(row.querySelector('time')).toHaveAttribute('datetime', '2026-12-15T09:40:00Z');
    expect(row).toHaveTextContent('took 40 min');
  });
});

describe('SyncHistory durations', () => {
  it('reads a long rebuild in hours, not thousands of seconds', () => {
    const cycle = { id: 3, kind: 'sync', started_at: '2026-12-15T09:00:00Z', finished_at: '2026-12-15T13:00:00Z', ok: true, summary: { indexed: 5 }, detail: '' };
    render(<SyncHistory cycles={[cycle]} />);
    expect(screen.getByText(/took 4 h/)).toBeInTheDocument();
    expect(screen.queryByText(/14400/)).not.toBeInTheDocument();
  });
});

describe('SyncHistory after a rebuild', () => {
  const wipe = { id: 8, kind: 'rebuild', started_at: '2026-12-15T09:00:00Z', finished_at: '2026-12-15T09:00:01Z', ok: true, summary: { rebuilt: 1 }, detail: '' };
  const read = { id: 9, kind: 'sync', started_at: '2026-12-15T09:00:02Z', finished_at: '2026-12-15T13:00:00Z', ok: true, summary: { indexed: 621 }, detail: '' };
  const before = { id: 7, kind: 'sync', started_at: '2026-12-15T08:00:00Z', finished_at: '2026-12-15T08:00:05Z', ok: true, summary: { indexed: 3 }, detail: '' };

  function rows(): HTMLElement[] {
    return screen.getAllByRole('listitem');
  }

  it('shows a finished rebuild as one row that carries the counts of the sync that read the archive again', () => {
    render(<SyncHistory cycles={[read, wipe, before]} />);
    expect(rows()).toHaveLength(2);
    expect(rows()[0]).toHaveTextContent('Index rebuilt');
    expect(rows()[0]).toHaveTextContent('621 indexed');
    expect(rows()[1]).toHaveTextContent('3 indexed');
  });

  it('dates the rebuild by the first sync after it and lists a later sync as its own row above it', () => {
    const later = { id: 10, kind: 'sync', started_at: '2026-12-15T14:00:00Z', finished_at: '2026-12-15T14:00:03Z', ok: true, summary: { indexed: 2 }, detail: '' };
    render(<SyncHistory cycles={[later, read, wipe]} />);
    expect(rows()).toHaveLength(2);
    expect(rows()[0]).toHaveTextContent('Sync finished');
    expect(rows()[0]).toHaveTextContent('2 indexed');
    expect(rows()[1]).toHaveTextContent('Index rebuilt');
    expect(rows()[1]?.querySelector('time')).toHaveAttribute('datetime', '2026-12-15T13:00:00Z');
  });

  it('lists the rows newest first by the time each one shows', () => {
    const sweep = { id: 10, kind: 'sweep', started_at: '2026-12-15T10:00:00Z', finished_at: '2026-12-15T10:00:01Z', ok: true, summary: { pruned: 1 }, detail: '' };
    render(<SyncHistory cycles={[sweep, read, wipe]} />);
    const times = rows().map((row) => row.querySelector('time')?.getAttribute('datetime') ?? '');
    expect(times).toEqual(['2026-12-15T13:00:00Z', '2026-12-15T10:00:00Z']);
  });
});
