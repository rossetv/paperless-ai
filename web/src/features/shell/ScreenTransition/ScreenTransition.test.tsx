import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import React from 'react';
import { MemoryRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { ScreenTransition } from './ScreenTransition';

interface FakeAnimation {
  keyframes: Keyframe[];
  finish: () => void;
  cancel: () => void;
  finished: Promise<void>;
}

let animations: FakeAnimation[] = [];

function installAnimate(): void {
  animations = [];
  Element.prototype.animate = function animate(keyframes: Keyframe[] | PropertyIndexedKeyframes | null) {
    let finish = (): void => undefined;
    const finished = new Promise<void>((resolve) => {
      finish = resolve;
    });
    const fake: FakeAnimation = { keyframes: keyframes as Keyframe[], finish, cancel: () => undefined, finished };
    animations.push(fake);
    return fake as unknown as Animation;
  };
  Element.prototype.getAnimations = () => [];
  window.scrollTo = vi.fn();
}

function Go(): React.ReactElement {
  const navigate = useNavigate();
  return (
    <>
      <button onClick={() => navigate('/library')}>library</button>
      <button onClick={() => navigate(-1)}>back</button>
      <button onClick={() => navigate('/?q=rent')}>ask about rent</button>
      <button onClick={() => navigate('/settings/users')}>users</button>
    </>
  );
}

function renderAt(path: string): void {
  render(
    <MemoryRouter initialEntries={[path]}>
      <ScreenTransition>{(shown) => <p>screen {shown.pathname + shown.search}</p>}</ScreenTransition>
      <Go />
    </MemoryRouter>,
  );
}

describe('ScreenTransition', () => {
  const realAnimate = Element.prototype.animate;
  const realGetAnimations = Element.prototype.getAnimations;
  beforeEach(installAnimate);
  afterEach(() => {
    Element.prototype.animate = realAnimate;
    Element.prototype.getAnimations = realGetAnimations;
  });

  it('shows the old screen alone until it has faded out, then the new one alone', async () => {
    renderAt('/');
    await userEvent.click(screen.getByRole('button', { name: 'library' }));

    expect(screen.getByText('screen /')).toBeInTheDocument();
    expect(screen.queryByText('screen /library')).not.toBeInTheDocument();
    expect(animations[0]?.keyframes).toEqual([{ opacity: 1 }, { opacity: 0 }]);

    await act(async () => animations[0]?.finish());

    expect(screen.getByText('screen /library')).toBeInTheDocument();
    expect(screen.queryByText('screen /')).not.toBeInTheDocument();
  });

  it('brings the new tab in from the side the nav moved toward', async () => {
    renderAt('/');
    await userEvent.click(screen.getByRole('button', { name: 'library' }));
    await act(async () => animations[0]?.finish());

    expect(animations.some((a) => a.keyframes[0]?.['left'] === '20px')).toBe(true);
  });

  it('under reduced motion only fades the new screen in', async () => {
    window.matchMedia = vi.fn((query: string) => ({ matches: query.includes('reduce') })) as unknown as typeof window.matchMedia;
    try {
      renderAt('/');
      await userEvent.click(screen.getByRole('button', { name: 'library' }));
      await act(async () => animations[0]?.finish());

      const entering = animations.slice(1);
      expect(entering.length).toBeGreaterThan(0);
      expect(entering.every((a) => a.keyframes.every((frame) => Object.keys(frame).join() === 'opacity'))).toBe(true);
    } finally {
      // @ts-expect-error jsdom has no matchMedia of its own
      delete window.matchMedia;
    }
  });

  it('swaps at once with no motion when only the query string changes', async () => {
    renderAt('/');
    await userEvent.click(screen.getByRole('button', { name: 'ask about rent' }));

    expect(screen.getByText('screen /?q=rent')).toBeInTheDocument();
    expect(animations).toHaveLength(0);
  });

  it('moves between sections of one screen without the screen leaving', async () => {
    renderAt('/settings');
    await userEvent.click(screen.getByRole('button', { name: 'users' }));

    expect(screen.getByText('screen /settings/users')).toBeInTheDocument();
    expect(animations.map((a) => a.keyframes)).toEqual([[{ opacity: 0 }, { opacity: 1 }]]);
  });

  it('swaps at once where nothing can animate', async () => {
    // @ts-expect-error removing the API the way an old browser lacks it
    delete Element.prototype.animate;
    renderAt('/');
    await userEvent.click(screen.getByRole('button', { name: 'library' }));

    expect(screen.getByText('screen /library')).toBeInTheDocument();
  });

  it('lets a redirect on the leaving screen navigate once, not on every render while it fades', async () => {
    const keys = new Set<string>();
    function Keys(): null {
      keys.add(useLocation().key);
      return null;
    }
    // A loop is cut off here so the test fails instead of hanging.
    const redirect = (): React.ReactNode =>
      keys.size > 10 ? null : <Navigate to="/login" replace state={{ from: '/library' }} />;
    render(
      <MemoryRouter initialEntries={['/library']}>
        <ScreenTransition>
          {(shown) => (
            <Routes location={shown}>
              <Route path="/library" element={redirect()} />
              <Route path="/login" element={<p>sign in</p>} />
            </Routes>
          )}
        </ScreenTransition>
        <Keys />
      </MemoryRouter>,
    );
    await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));

    expect(keys.size).toBe(2);
    await act(async () => animations[0]?.finish());
    expect(screen.getByText('sign in')).toBeInTheDocument();
  });

  describe('scroll', () => {
    function scrollTo(y: number): void {
      Object.defineProperty(window, 'scrollY', { value: y, configurable: true });
      window.dispatchEvent(new Event('scroll'));
    }

    async function leaveAndReturn(): Promise<void> {
      renderAt('/');
      scrollTo(279);
      await userEvent.click(screen.getByRole('button', { name: 'library' }));
      await act(async () => animations[0]?.finish());
      scrollTo(0);
      await userEvent.click(screen.getByRole('button', { name: 'back' }));
      await act(async () => animations[animations.length - 1]?.finish());
    }

    afterEach(() => scrollTo(0));

    it('starts a new screen at its top and returns Back to where the old one was left', async () => {
      await leaveAndReturn();

      expect(screen.getByText('screen /')).toBeInTheDocument();
      expect(window.scrollTo).toHaveBeenNthCalledWith(1, 0, 0);
      expect(window.scrollTo).toHaveBeenLastCalledWith(0, 279);
    });

    describe('when the screen comes back shorter than it was left, its list still loading', () => {
      let height = 0;
      let resized: (() => void) | undefined;
      const realResizeObserver = globalThis.ResizeObserver;

      beforeEach(() => {
        height = 300;
        // Like a browser: a page cannot scroll past its own end.
        window.scrollTo = vi.fn((_x: number, y: number) => scrollTo(Math.min(y, height))) as unknown as typeof window.scrollTo;
        globalThis.ResizeObserver = class {
          constructor(callback: () => void) {
            resized = callback;
          }
          observe(): void {}
          disconnect(): void {
            resized = undefined;
          }
        } as unknown as typeof ResizeObserver;
      });
      afterEach(() => {
        globalThis.ResizeObserver = realResizeObserver;
      });

      async function returnShort(): Promise<void> {
        renderAt('/');
        scrollTo(279);
        await userEvent.click(screen.getByRole('button', { name: 'library' }));
        await act(async () => animations[0]?.finish());
        height = 0;
        await userEvent.click(screen.getByRole('button', { name: 'back' }));
        await act(async () => animations[animations.length - 1]?.finish());
      }

      it('reaches the place once the list has loaded', async () => {
        await returnShort();
        expect(window.scrollY).toBe(0);

        height = 2000;
        act(() => resized?.());
        expect(window.scrollY).toBe(279);
      });

      it('stops waiting once the person scrolls themselves', async () => {
        await returnShort();
        act(() => window.dispatchEvent(new Event('wheel')));

        height = 2000;
        act(() => resized?.());
        expect(window.scrollY).toBe(0);
      });
    });

    it('takes over scroll restoration from the browser while mounted', () => {
      renderAt('/');
      expect(history.scrollRestoration).toBe('manual');
    });

    it('returns Back to the place it was left under reduced motion too', async () => {
      window.matchMedia = vi.fn((query: string) => ({ matches: query.includes('reduce') })) as unknown as typeof window.matchMedia;
      try {
        await leaveAndReturn();
        expect(window.scrollTo).toHaveBeenLastCalledWith(0, 279);
      } finally {
        // @ts-expect-error jsdom has no matchMedia of its own
        delete window.matchMedia;
      }
    });
  });
});
