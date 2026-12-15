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
    expect(row).toHaveTextContent('took 2400 s');
  });
});
