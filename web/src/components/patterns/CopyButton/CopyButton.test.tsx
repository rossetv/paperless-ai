import React from 'react';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { CopyButton } from './CopyButton';

// What the tests replace, put back after each.
const realInnerHeight = Object.getOwnPropertyDescriptor(window, 'innerHeight');
const realExecCommand = Object.getOwnPropertyDescriptor(document, 'execCommand');

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  if (realExecCommand === undefined) Reflect.deleteProperty(document, 'execCommand');
  else Object.defineProperty(document, 'execCommand', realExecCommand);
});

describe('CopyButton', () => {
  it('tells a refused copy for a few seconds, then clears it, with the button always named Copy after the failure has been read', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: () => Promise.reject(new Error('no')) } });
    document.execCommand = () => false;
    render(<CopyButton text="hello" />);
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByRole('status')).toHaveTextContent(/couldn.t copy/i);
    expect(screen.queryByRole('alert')).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(screen.getByRole('status')).toHaveTextContent(/couldn.t copy/i);
    await act(() => vi.advanceTimersByTimeAsync(1500));
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
  });

  describe('where a refused copy is told', () => {
    const VIEW = { width: 320, height: 300 };

    /** A button low in the window, so the note has no room below it unless a bar says otherwise. */
    function setUp(bars: { top: number; bottom: number; left?: number; right?: number; style?: string; tag?: string }[], button = { top: 140, bottom: 170 }) {
      Object.defineProperty(window, 'innerHeight', { value: VIEW.height, configurable: true });
      Object.defineProperty(document.documentElement, 'clientWidth', { value: VIEW.width, configurable: true });
      for (const bar of bars) {
        const el = document.createElement(bar.tag ?? 'header');
        el.style.cssText = `position: fixed; ${bar.style ?? ''}`;
        el.getBoundingClientRect = () =>
          ({ top: bar.top, bottom: bar.bottom, left: bar.left ?? 0, right: bar.right ?? VIEW.width, height: bar.bottom - bar.top, width: (bar.right ?? VIEW.width) - (bar.left ?? 0) }) as DOMRect;
        document.body.append(el);
      }
      vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: () => Promise.reject(new Error('no')) } });
      document.execCommand = () => false;
      const proto = HTMLElement.prototype.getBoundingClientRect;
      vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
        if (this.getAttribute('aria-hidden') === 'true' && this.textContent?.includes("Couldn't copy")) {
          return { top: 0, bottom: 40, left: 20, right: 140, height: 40, width: 120 } as DOMRect;
        }
        if (this.className.includes('anchor')) {
          return { top: button.top, bottom: button.bottom, left: 20, right: 100, height: button.bottom - button.top, width: 80 } as DOMRect;
        }
        return proto.call(this);
      });
    }

    async function refuse(): Promise<HTMLElement> {
      const { container } = render(<CopyButton text="hello" />);
      fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
      await act(() => Promise.resolve());
      await act(() => Promise.resolve());
      return container.querySelector('[aria-hidden="true"][class*="callout"]') as HTMLElement;
    }

    afterEach(() => {
      vi.restoreAllMocks();
      document.body.querySelectorAll('header, div[aria-hidden]').forEach((n) => n.remove());
      if (realInnerHeight === undefined) Reflect.deleteProperty(window, 'innerHeight');
      else Object.defineProperty(window, 'innerHeight', realInnerHeight);
      Reflect.deleteProperty(document.documentElement, 'clientWidth');
    });

    it('stays below the button when a bar is hidden, even if it would be in the way', async () => {
      setUp([{ top: 180, bottom: 260, style: 'visibility: hidden;' }]);
      expect((await refuse()).dataset['above']).toBeUndefined();
    });

    it('stays below the button when a bar is see-through, even if it would be in the way', async () => {
      setUp([{ top: 180, bottom: 260, style: 'opacity: 0;' }]);
      expect((await refuse()).dataset['above']).toBeUndefined();
    });

    it('does not count a bar that is out to the side of the note', async () => {
      setUp([{ top: 180, bottom: 260, left: 200, right: 320 }]);
      expect((await refuse()).dataset['above']).toBeUndefined();
    });

    it('judges each bar against the places the note could take, not by which half of the window the bar is in', async () => {
      // A bar centred in the lower half but standing above the button: the room below is clear, so the note stays there.
      setUp([{ top: 100, bottom: 200 }], { top: 220, bottom: 250 });
      expect((await refuse()).dataset['above']).toBeUndefined();
    });

    it('goes above when a bar covers the room below and above is clear', async () => {
      setUp([{ top: 180, bottom: 260 }]);
      expect((await refuse()).dataset['above']).toBe('');
    });

    it('stays below when the fade over the top of the window covers the room above more than the bar covers below', async () => {
      // Above is the window top and the fade, so it is no clearer than under the bar below.
      setUp([
        { top: 180, bottom: 230 },
        { top: 0, bottom: 150, tag: 'div', style: 'opacity: 1;' },
      ]);
      document.querySelectorAll('div[style*="fixed"]').forEach((n) => n.setAttribute('aria-hidden', 'true'));
      expect((await refuse()).dataset['above']).toBeUndefined();
    });
  });
});
