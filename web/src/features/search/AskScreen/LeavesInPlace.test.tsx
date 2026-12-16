import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render } from '@testing-library/react';
import { LeavesInPlace } from './LeavesInPlace';

let finish: () => void = () => undefined;

function motion(reduced: boolean): void {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: reduced && query === '(prefers-reduced-motion: reduce)',
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
}

function Screen({ shown }: { shown: 'home' | 'answer' }): React.ReactElement {
  return (
    <div data-testid="views">
      {shown === 'home' ? (
        <LeavesInPlace key="home">
          <h1 id="title">Ask your documents</h1>
        </LeavesInPlace>
      ) : (
        <LeavesInPlace key="answer">
          <p>The answer</p>
        </LeavesInPlace>
      )}
    </div>
  );
}

const copies = (container: HTMLElement) => container.querySelectorAll('[aria-hidden="true"]');

beforeEach(() => {
  // jsdom lays nothing out and cannot animate; the view stands somewhere and animations end when told.
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue({ top: 120, left: 40, width: 640, height: 300 } as DOMRect);
  Element.prototype.animate = vi.fn(() => {
    const finished = new Promise<void>((resolve) => {
      finish = resolve;
    });
    return { finished, cancel: () => undefined } as unknown as Animation;
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  delete (Element.prototype as Partial<Element>).animate;
});

describe('LeavesInPlace', () => {
  it('fades a still copy of the view that went where it stood, then takes the copy away', async () => {
    motion(false);
    const { container, rerender } = render(<Screen shown="home" />);
    rerender(<Screen shown="answer" />);
    await act(async () => undefined);

    const [copy] = copies(container);
    expect(copy).toHaveTextContent('Ask your documents');
    expect(copy).toHaveStyle({ top: '120px', left: '40px', width: '640px' });
    expect(copy?.querySelector('[id]')).toBeNull();
    expect(container).toHaveTextContent('The answer');

    await act(async () => finish());
    expect(copies(container)).toHaveLength(0);
  });

  it('under reduced motion lets the view go at once, with no copy left fading', async () => {
    motion(true);
    const { container, rerender } = render(<Screen shown="home" />);
    rerender(<Screen shown="answer" />);
    await act(async () => undefined);

    expect(copies(container)).toHaveLength(0);
    expect(Element.prototype.animate).not.toHaveBeenCalled();
  });

  it('builds no copy when the whole screen goes, not just the view', async () => {
    motion(false);
    const clone = vi.spyOn(Node.prototype, 'cloneNode');
    const { unmount } = render(<Screen shown="home" />);
    unmount();
    await act(async () => undefined);

    expect(clone).not.toHaveBeenCalled();
  });

  it('leaves no copy when the view is mounted twice in development', async () => {
    motion(false);
    const { container } = render(
      <React.StrictMode>
        <Screen shown="home" />
      </React.StrictMode>,
    );
    await act(async () => undefined);

    expect(copies(container)).toHaveLength(0);
  });
});
