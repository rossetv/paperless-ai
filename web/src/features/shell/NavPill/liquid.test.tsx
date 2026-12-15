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

  it('lets go of a press when the browser cancels the touch', () => {
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => frames.push(cb));
    vi.stubGlobal('cancelAnimationFrame', () => undefined);
    let now = 0;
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
      vi.unstubAllGlobals();
    }
  });
});
