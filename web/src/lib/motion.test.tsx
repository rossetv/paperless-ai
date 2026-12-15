import { act, render, screen } from '@testing-library/react';
import { playExit, readDurationToken, usePresence } from './motion';

/** A stand-in for the Web Animations API whose animations finish when told to. */
function stubAnimate() {
  const animations: Array<{ frames: Keyframe[]; finish: () => void; cancel: ReturnType<typeof vi.fn> }> = [];
  const animate = vi.fn(function (this: Element, frames: Keyframe[]) {
    let finish = (): void => {};
    const finished = new Promise<void>((resolve) => {
      finish = resolve;
    });
    const cancel = vi.fn();
    animations.push({ frames, finish, cancel });
    return { finished, cancel } as unknown as Animation;
  });
  Element.prototype.animate = animate as unknown as Element['animate'];
  return animations;
}

function Box({ open }: { open: boolean }) {
  const { present, leaving, ref } = usePresence<HTMLDivElement>(open, (element, signal) =>
    playExit(element, [{ opacity: 1 }, { opacity: 0 }], signal),
  );
  return present ? (
    <div ref={ref} data-testid="box" data-leaving={leaving}>
      Box
    </div>
  ) : null;
}

const originalAnimate = Element.prototype.animate;

afterEach(() => {
  Element.prototype.animate = originalAnimate;
  vi.unstubAllGlobals();
});

describe('usePresence', () => {
  it('unmounts at once where nothing can animate', () => {
    const { rerender } = render(<Box open />);
    rerender(<Box open={false} />);
    expect(screen.queryByTestId('box')).not.toBeInTheDocument();
  });

  it('keeps the element through its exit, then unmounts it', async () => {
    const animations = stubAnimate();
    const { rerender } = render(<Box open />);
    rerender(<Box open={false} />);
    expect(screen.getByTestId('box')).toHaveAttribute('data-leaving', 'true');
    expect(animations).toHaveLength(1);
    await act(async () => animations[0]?.finish());
    expect(screen.queryByTestId('box')).not.toBeInTheDocument();
  });

  it('cancels the exit when reopened before it ends', async () => {
    const animations = stubAnimate();
    const { rerender } = render(<Box open />);
    rerender(<Box open={false} />);
    rerender(<Box open />);
    expect(animations[0]?.cancel).toHaveBeenCalled();
    await act(async () => animations[0]?.finish());
    expect(screen.getByTestId('box')).toHaveAttribute('data-leaving', 'false');
  });
});

describe('playExit', () => {
  it('keeps only the fade under reduced motion', () => {
    const animations = stubAnimate();
    vi.stubGlobal('matchMedia', (query: string) => ({ matches: query.includes('reduced-motion'), media: query }));
    void playExit(document.body, [
      { opacity: 1, transform: 'none' },
      { opacity: 0, transform: 'translateY(100%)' },
    ]);
    expect(animations[0]?.frames).toEqual([{ opacity: 1 }, { opacity: 0 }]);
  });
});

describe('readDurationToken', () => {
  it('reads milliseconds and seconds, and falls back when the token is missing', () => {
    document.documentElement.style.setProperty('--test-ms', '240ms');
    document.documentElement.style.setProperty('--test-s', '0.35s');
    expect(readDurationToken('--test-ms', 1)).toBe(240);
    expect(readDurationToken('--test-s', 1)).toBe(350);
    expect(readDurationToken('--test-missing', 160)).toBe(160);
  });
});
