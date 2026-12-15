import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import React from 'react';
import { MemoryRouter, useNavigate } from 'react-router-dom';
import { useRouteAnnounce } from './useRouteAnnounce';

let setHeading: (h: string | null) => void;
let go: (to: string | number) => void;

function Harness(): React.ReactElement {
  const wrapper = React.useRef<HTMLDivElement>(null);
  const [heading, set] = React.useState<string | null>(null);
  const navigate = useNavigate();
  setHeading = set;
  go = navigate as (to: string | number) => void;
  useRouteAnnounce(wrapper);
  return (
    <div ref={wrapper} tabIndex={-1} data-testid="wrapper">
      {/* a changing key replaces the element, like a loading branch swapping layouts */}
      {heading !== null && <h1 key={heading}>{heading}</h1>}
      <button type="button">other</button>
    </div>
  );
}

function renderAt(entries: string[] = ['/library']): void {
  render(
    <MemoryRouter initialEntries={entries} initialIndex={entries.length - 1}>
      <Harness />
    </MemoryRouter>,
  );
}

const flush = (): Promise<void> => act(async () => {});

describe('useRouteAnnounce late headings', () => {
  it('focuses a heading that renders after the navigation commits', async () => {
    renderAt();
    act(() => go('/index'));
    expect(screen.getByTestId('wrapper')).toHaveFocus();
    act(() => setHeading('Index'));
    await flush();
    expect(screen.getByRole('heading', { name: 'Index' })).toHaveFocus();
  });

  it('refocuses a heading that is replaced after it took focus', async () => {
    renderAt();
    act(() => setHeading('Loading'));
    act(() => go('/index'));
    expect(screen.getByRole('heading', { name: 'Loading' })).toHaveFocus();
    act(() => setHeading('Index'));
    await flush();
    expect(screen.getByRole('heading', { name: 'Index' })).toHaveFocus();
  });

  it('does not outline the heading it focuses', () => {
    renderAt();
    act(() => setHeading('Index'));
    act(() => go('/index'));
    expect(screen.getByRole('heading', { name: 'Index' })).toHaveStyle({ outlineStyle: 'none' });
  });

  it('restores the heading outline once it blurs', () => {
    renderAt();
    act(() => setHeading('Index'));
    act(() => go('/index'));
    const h1 = screen.getByRole('heading', { name: 'Index' });
    expect(h1.style.outlineStyle).toBe('none');
    act(() => screen.getByRole('button', { name: 'other' }).focus());
    expect(h1.style.outline).toBe('');
  });

  it('stops waiting once a key is pressed', async () => {
    renderAt();
    act(() => go('/index'));
    await userEvent.keyboard('a');
    act(() => setHeading('Index'));
    await flush();
    expect(screen.getByRole('heading', { name: 'Index' })).not.toHaveFocus();
  });

  it('does not steal focus the user moved elsewhere', async () => {
    renderAt();
    act(() => go('/index'));
    act(() => screen.getByRole('button', { name: 'other' }).focus());
    act(() => setHeading('Index'));
    await flush();
    expect(screen.getByRole('button', { name: 'other' })).toHaveFocus();
  });

  it('stops observing on unmount and on the next navigation', () => {
    const disconnect = vi.spyOn(MutationObserver.prototype, 'disconnect');
    renderAt();
    act(() => go('/index'));
    act(() => go('/settings'));
    expect(disconnect).toHaveBeenCalledTimes(1);
    disconnect.mockClear();
    cleanup();
    expect(disconnect).toHaveBeenCalledTimes(1);
    disconnect.mockRestore();
  });

  describe('scrolling', () => {
    const focusOptions = (spy: { mock: { calls: unknown[][] } }): unknown[] =>
      spy.mock.calls.map((call) => call[0]);

    afterEach(() => vi.restoreAllMocks());

    // The screen transition owns the scroll position; focusing the heading must never move it.
    it('does not scroll when focusing after a fresh navigation, the first time or on a refocus', async () => {
      const focus = vi.spyOn(HTMLElement.prototype, 'focus');
      renderAt();
      act(() => setHeading('Loading'));
      act(() => go('/index'));
      act(() => setHeading('Index'));
      await flush();
      expect(screen.getByRole('heading', { name: 'Index' })).toHaveFocus();
      expect(focusOptions(focus).length).toBeGreaterThan(1);
      expect(focusOptions(focus).every((o) => (o as FocusOptions | undefined)?.preventScroll === true)).toBe(true);
    });

    it('does not scroll when focusing after Back, the first time or on a refocus', async () => {
      renderAt(['/library', '/index']);
      act(() => setHeading('Loading'));
      const focus = vi.spyOn(HTMLElement.prototype, 'focus');
      act(() => go(-1));
      act(() => setHeading('Library'));
      await flush();
      expect(screen.getByRole('heading', { name: 'Library' })).toHaveFocus();
      expect(focusOptions(focus).length).toBeGreaterThan(1);
      expect(focusOptions(focus).every((o) => (o as FocusOptions).preventScroll === true)).toBe(true);
    });
  });

  describe('across a screen change', () => {
    let setShown: (path: string) => void;
    let setField: (on: boolean) => void;

    /** Like the shell: the screen on view trails the URL, and a screen may focus a field of its own on arrival. */
    function Trailing(): React.ReactElement {
      const wrapper = React.useRef<HTMLDivElement>(null);
      const [shown, set] = React.useState('/library');
      const [heading, setH] = React.useState<string | null>(null);
      const [field, setF] = React.useState(false);
      const navigate = useNavigate();
      setShown = set;
      setHeading = setH;
      setField = setF;
      go = navigate as (to: string | number) => void;
      useRouteAnnounce(wrapper, shown);
      return (
        <div ref={wrapper} tabIndex={-1} data-testid="wrapper">
          {heading !== null && <h1 key={heading}>{heading}</h1>}
          {field && <AutoFocused />}
        </div>
      );
    }

    function AutoFocused(): React.ReactElement {
      const ref = React.useRef<HTMLInputElement>(null);
      React.useEffect(() => ref.current?.focus({ preventScroll: true }), []);
      return <input ref={ref} aria-label="Ask about this" />;
    }

    afterEach(() => vi.restoreAllMocks());

    it('lets a page left behind no longer move focus once Back has been pressed', async () => {
      render(
        <MemoryRouter initialEntries={['/library']}>
          <Trailing />
        </MemoryRouter>,
      );
      act(() => go('/index'));
      act(() => setShown('/index'));
      const focus = vi.spyOn(HTMLElement.prototype, 'focus');
      act(() => go(-1));
      // The page Back leaves is still on view while its heading arrives late.
      act(() => setHeading('Index'));
      await flush();
      expect(focus.mock.calls.filter((call) => (call[0] as FocusOptions | undefined)?.preventScroll !== true)).toEqual([]);
    });

    it('leaves focus on a field the arriving screen focused itself', async () => {
      render(
        <MemoryRouter initialEntries={['/library']}>
          <Trailing />
        </MemoryRouter>,
      );
      act(() => {
        go('/');
        setShown('/');
        setHeading('Ask');
        setField(true);
      });
      await flush();
      expect(screen.getByRole('textbox', { name: 'Ask about this' })).toHaveFocus();
    });
  });

  describe('watch window', () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it('still focuses a heading that appears after a slow load', async () => {
      renderAt();
      act(() => go('/settings'));
      await act(async () => { vi.advanceTimersByTime(3000); });
      act(() => setHeading('Settings'));
      await flush();
      expect(screen.getByRole('heading', { name: 'Settings' })).toHaveFocus();
    });

    it('stops waiting once a pointer is pressed', async () => {
      renderAt();
      act(() => go('/index'));
      fireEvent.pointerDown(document.body);
      act(() => setHeading('Index'));
      await flush();
      expect(screen.getByRole('heading', { name: 'Index' })).not.toHaveFocus();
    });

    it('stops waiting when the time runs out', async () => {
      renderAt();
      act(() => go('/index'));
      await act(async () => { vi.advanceTimersByTime(10_001); });
      act(() => setHeading('Index'));
      await flush();
      expect(screen.getByRole('heading', { name: 'Index' })).not.toHaveFocus();
    });
  });
});
