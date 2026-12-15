import { render } from '@testing-library/react';
import { useRef } from 'react';
import { leanTargets, useLiquidHighlight, stepEdge, type Edge } from './liquid';

describe('stepEdge', () => {
  it('settles on its target within a second without overshooting', () => {
    let edge: Edge = { x: 0, v: 0 };
    let furthest = 0;
    for (let i = 0; i < 60; i += 1) {
      edge = stepEdge(edge, 100, 190, 1 / 60);
      furthest = Math.max(furthest, edge.x);
    }
    expect(edge.x).toBeCloseTo(100, 0);
    expect(furthest).toBeLessThan(101);
  });

  it('closes on its target faster when stiffer', () => {
    const lazy = stepEdge({ x: 0, v: 0 }, 100, 190, 0.05);
    const stiff = stepEdge({ x: 0, v: 0 }, 100, 620, 0.05);
    expect(stiff.x).toBeGreaterThan(lazy.x);
  });
});

describe('leanTargets', () => {
  it('stretches toward a pointer beside the tab, by at most 16px', () => {
    expect(leanTargets(10, 60, 80)).toEqual([10, 63.2]);
    expect(leanTargets(100, 150, 0)).toEqual([84, 150]);
  });

  it('keeps the tab edges for a pointer over the tab or none', () => {
    expect(leanTargets(10, 60, 30)).toEqual([10, 60]);
    expect(leanTargets(10, 60, null)).toEqual([10, 60]);
  });
});

describe('useLiquidHighlight', () => {
  function Bar(): React.ReactElement {
    const container = useRef<HTMLDivElement>(null);
    const blob = useRef<HTMLDivElement>(null);
    useLiquidHighlight(container, blob, 'a');
    return (
      <div ref={container}>
        <span data-key="a">A</span>
        <div ref={blob} data-testid="blob" />
      </div>
    );
  }

  function Tabs({ active }: { active: string }): React.ReactElement {
    const container = useRef<HTMLDivElement>(null);
    const blob = useRef<HTMLDivElement>(null);
    useLiquidHighlight(container, blob, active);
    return (
      <div ref={container}>
        <span data-key="a" />
        <span data-key="b" />
        <div ref={blob} data-testid="blob" />
      </div>
    );
  }

  it('slides to a tab across the bar and comes to rest in about 300ms, never passing it', () => {
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => frames.push(cb));
    vi.stubGlobal('cancelAnimationFrame', () => undefined);
    const now = vi.spyOn(performance, 'now').mockReturnValue(0);
    try {
      const { container, rerender, getByTestId } = render(<Tabs active="a" />);
      const [a, b] = Array.from(container.querySelectorAll('span'));
      for (const [el, left] of [[a, 0], [b, 300]] as const) {
        Object.defineProperty(el, 'offsetLeft', { value: left });
        Object.defineProperty(el, 'offsetWidth', { value: 80 });
      }
      rerender(<Tabs active="a" />);
      rerender(<Tabs active="b" />);
      const blob = getByTestId('blob');
      const left = (): number => Number(/translateX\(([-\d.]+)px/.exec(blob.style.transform)?.[1]);
      let ms = 0;
      let furthest = 0;
      let restedAt: number | null = null;
      while (frames.length > 0 && ms < 2000) {
        ms += 1000 / 60;
        frames.shift()?.(ms);
        const right = left() + parseFloat(blob.style.width);
        furthest = Math.max(furthest, right);
        const resting = Math.abs(left() - 300) < 0.5 && Math.abs(right - 380) < 0.5;
        if (!resting) restedAt = null;
        else restedAt ??= ms;
      }
      expect(restedAt).not.toBeNull();
      expect(restedAt).toBeLessThan(320);
      // The loop stops soon after, once the last fraction of a pixel is gone.
      expect(ms).toBeLessThan(450);
      expect(furthest).toBeLessThan(381);
    } finally {
      now.mockRestore();
      vi.unstubAllGlobals();
    }
  });

  it('lets go of a press when the browser cancels the touch', () => {
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => frames.push(cb));
    vi.stubGlobal('cancelAnimationFrame', () => undefined);
    // Frame stamps and performance.now() share one clock, as in a browser; a real now() runs
    // seconds ahead of the stamps on a slow machine and turns the first step backwards.
    let now = 0;
    const clock = vi.spyOn(performance, 'now').mockImplementation(() => now);
    const settle = (): void => {
      for (let i = 0; i < 120 && frames.length > 0; i++) frames.shift()?.((now += 16));
    };
    const scale = (blob: HTMLElement): number => Number(/scale\(([\d.]+)/.exec(blob.style.transform)?.[1]);
    try {
      const { getByTestId, container } = render(<Bar />);
      const blob = getByTestId('blob');
      container.querySelector('span')?.dispatchEvent(new Event('pointerdown', { bubbles: true }));
      settle();
      expect(scale(blob)).toBeCloseTo(0.97, 2);

      window.dispatchEvent(new Event('pointercancel'));
      settle();
      expect(scale(blob)).toBeCloseTo(1, 2);
    } finally {
      clock.mockRestore();
      vi.unstubAllGlobals();
    }
  });
});
