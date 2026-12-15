import { act, renderHook } from '@testing-library/react';
import { useNavAway } from './useNavAway';

function scrollTo(y: number): void {
  act(() => {
    window.scrollY = y;
    window.dispatchEvent(new Event('scroll'));
  });
}

describe('useNavAway', () => {
  beforeEach(() => {
    window.scrollY = 0;
  });

  it('steps aside on scrolling down and comes back on scrolling up', () => {
    const { result } = renderHook(() => useNavAway(true));
    scrollTo(30);
    scrollTo(200);
    expect(result.current).toBe(true);
    scrollTo(150);
    expect(result.current).toBe(false);
  });

  it('stays while near the top', () => {
    const { result } = renderHook(() => useNavAway(true));
    scrollTo(20);
    expect(result.current).toBe(false);
  });

  it('comes back at once when no longer enabled', () => {
    const { result, rerender } = renderHook(({ on }) => useNavAway(on), { initialProps: { on: true } });
    scrollTo(300);
    expect(result.current).toBe(true);
    rerender({ on: false });
    expect(result.current).toBe(false);
  });
});
