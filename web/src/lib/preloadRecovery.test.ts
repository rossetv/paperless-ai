import { recoverPageLoad } from './preloadRecovery';

describe('recoverPageLoad', () => {
  const reload = vi.fn();
  let where: { pathname: string; reload: () => void };

  beforeEach(() => {
    vi.useFakeTimers();
    window.sessionStorage.clear();
    reload.mockClear();
    where = { ...window.location, pathname: '/', reload };
    vi.stubGlobal('location', where);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('passes a loaded module through', async () => {
    await expect(recoverPageLoad(() => Promise.resolve({ page: 1 }))).resolves.toEqual({ page: 1 });
  });

  it('keeps waiting instead of failing, then reloads once, when the file does not load', async () => {
    const settled = vi.fn();
    void recoverPageLoad(() => Promise.reject(new Error('Unable to preload CSS'))).then(settled, settled);
    await vi.advanceTimersByTimeAsync(500);
    expect(reload).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(600);
    expect(reload).toHaveBeenCalledTimes(1);
    expect(settled).not.toHaveBeenCalled();
  });

  it('treats a missing module as a failed load', async () => {
    void recoverPageLoad(() => Promise.resolve(undefined));
    await vi.advanceTimersByTimeAsync(1100);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('throws the error when a reload was just made, so a broken deploy ends in the error screen and not a loop', async () => {
    window.sessionStorage.setItem('preload-reloaded-at', String(Date.now()));
    await expect(recoverPageLoad(() => Promise.reject(new Error('gone')))).rejects.toThrow('gone');
    await vi.advanceTimersByTimeAsync(2000);
    expect(reload).not.toHaveBeenCalled();
  });

  it('throws the error when the reload mark cannot be read or written, so there is no loop and no endless loader', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    await expect(recoverPageLoad(() => Promise.reject(new Error('gone')))).rejects.toThrow('gone');
    vi.restoreAllMocks();
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('full');
    });
    const settled = vi.fn();
    void recoverPageLoad(() => Promise.reject(new Error('gone'))).then(settled, settled);
    await vi.advanceTimersByTimeAsync(2000);
    expect(reload).not.toHaveBeenCalled();
    vi.restoreAllMocks();
  });

  it('does not reload when the person has moved to another page before the reload is due', async () => {
    where.pathname = '/library';
    void recoverPageLoad(() => Promise.reject(new Error('aborted')));
    await vi.advanceTimersByTimeAsync(500);
    where.pathname = '/';
    await vi.advanceTimersByTimeAsync(1000);
    expect(reload).not.toHaveBeenCalled();
  });
});
