import { act, renderHook } from '@testing-library/react';
import { usePhoneViewport } from './usePhoneViewport';

describe('usePhoneViewport', () => {
  afterEach(() => {
    // @ts-expect-error jsdom has no matchMedia of its own
    delete window.matchMedia;
  });

  it('follows the viewport as it turns from desktop to phone', () => {
    let phone = false;
    const listeners = new Set<() => void>();
    window.matchMedia = vi.fn(() => ({
      get matches() {
        return phone;
      },
      addEventListener: (_: string, listener: () => void) => listeners.add(listener),
      removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
    })) as unknown as typeof window.matchMedia;

    const { result } = renderHook(() => usePhoneViewport());
    expect(result.current).toBe(false);

    phone = true;
    act(() => listeners.forEach((listener) => listener()));
    expect(result.current).toBe(true);
  });
});
