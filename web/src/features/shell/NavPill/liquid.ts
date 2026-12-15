import { useLayoutEffect, useRef, type RefObject } from 'react';
import { prefersReducedMotion } from '../../../lib/motion';

/** One edge of the highlight: where it is and how fast it moves, in px and px/s. */
export interface Edge {
  x: number;
  v: number;
}

/** The edge that leads a move is stiff and the one that trails is lazy, so the highlight stretches like a drop. */
const LEAD = 2900;
const TRAIL = 900;
const MAX_LEAN = 16;
const LEAN = 0.16;
const MAX_STEP_S = 0.032;

/**
 * Moves a critically damped spring one step toward `target`. The step is solved exactly rather
 * than integrated, so a stiff spring stays steady at any frame rate and never overshoots far.
 */
export function stepEdge(edge: Edge, target: number, stiffness: number, dt: number): Edge {
  const omega = Math.sqrt(stiffness);
  const offset = edge.x - target;
  const pull = edge.v + omega * offset;
  const decay = Math.exp(-omega * dt);
  return { x: target + (offset + pull * dt) * decay, v: (edge.v - omega * pull * dt) * decay };
}

/** The highlight's target edges for a tab, stretched up to 16px toward a pointer resting beside it. */
export function leanTargets(left: number, right: number, pointer: number | null): [number, number] {
  if (pointer === null) return [left, right];
  if (pointer > right) return [left, right + Math.min(MAX_LEAN, (pointer - right) * LEAN)];
  if (pointer < left) return [left - Math.min(MAX_LEAN, (left - pointer) * LEAN), right];
  return [left, right];
}

/**
 * Drives `blob` under the element in `container` marked `data-key={activeKey}`:
 * two edges on springs, a slight swell under the pointer and a squeeze on press.
 * Under reduced motion it moves at once.
 */
export function useLiquidHighlight(
  container: RefObject<HTMLElement | null>,
  blob: RefObject<HTMLElement | null>,
  activeKey: string | null,
): void {
  const state = useRef({
    left: { x: 0, v: 0 },
    right: { x: 0, v: 0 },
    swell: 1,
    swellV: 0,
    pointer: null as number | null,
    pressed: false,
    frame: 0,
    last: 0,
    placed: false,
    key: activeKey,
  });

  useLayoutEffect(() => {
    const el = container.current;
    const pill = blob.current;
    if (el === null || pill === null) return undefined;
    const s = state.current;
    s.key = activeKey;

    const tab = (): HTMLElement | null =>
      s.key === null ? null : el.querySelector<HTMLElement>(`[data-key="${s.key}"]`);

    const paint = (): void => {
      const target = tab();
      pill.style.opacity = target === null ? '0' : '1';
      const width = Math.max(12, s.right.x - s.left.x);
      const tabWidth = target?.offsetWidth ?? width;
      const squash = Math.max(0.84, Math.min(1, Math.sqrt(tabWidth / width)));
      pill.style.width = `${width}px`;
      pill.style.transform = `translateX(${s.left.x}px) scale(${s.swell}, ${s.swell * squash})`;
    };

    const targets = (): [number, number] | null => {
      const target = tab();
      if (target === null) return null;
      const left = target.offsetLeft;
      return leanTargets(left, left + target.offsetWidth, prefersReducedMotion() ? null : s.pointer);
    };

    const snap = (): void => {
      cancelAnimationFrame(s.frame);
      s.frame = 0;
      const t = targets();
      if (t !== null) {
        s.left = { x: t[0], v: 0 };
        s.right = { x: t[1], v: 0 };
        s.placed = true;
      }
      s.swell = 1;
      s.swellV = 0;
      paint();
    };

    const tick = (now: number): void => {
      const dt = Math.min(MAX_STEP_S, (now - s.last) / 1000);
      s.last = now;
      const t = targets();
      if (t === null) {
        s.frame = 0;
        paint();
        return;
      }
      const [tl, tr] = t;
      s.left = stepEdge(s.left, tl, tl < s.left.x - 0.5 ? LEAD : TRAIL, dt);
      s.right = stepEdge(s.right, tr, tr > s.right.x + 0.5 ? LEAD : TRAIL, dt);
      const swellTarget = s.pressed ? 0.97 : s.pointer !== null ? 1.03 : 1;
      s.swellV += (-420 * (s.swell - swellTarget) - 41 * s.swellV) * dt;
      s.swell += s.swellV * dt;
      paint();
      const settled =
        Math.abs(s.left.x - tl) < 0.15 &&
        Math.abs(s.right.x - tr) < 0.15 &&
        Math.abs(s.left.v) + Math.abs(s.right.v) < 1 &&
        Math.abs(s.swell - swellTarget) < 0.002;
      s.frame = settled ? 0 : requestAnimationFrame(tick);
    };

    const kick = (): void => {
      if (prefersReducedMotion() || !s.placed) {
        snap();
        return;
      }
      if (s.frame !== 0) return;
      s.last = performance.now();
      s.frame = requestAnimationFrame(tick);
    };

    kick();

    const onMove = (event: PointerEvent): void => {
      if (event.pointerType === 'touch') return;
      s.pointer = event.clientX - el.getBoundingClientRect().left;
      kick();
    };
    const onLeave = (): void => {
      s.pointer = null;
      kick();
    };
    const onDown = (): void => {
      s.pressed = true;
      kick();
    };
    const onUp = (): void => {
      if (!s.pressed) return;
      s.pressed = false;
      kick();
    };
    el.addEventListener('pointermove', onMove);
    el.addEventListener('pointerleave', onLeave);
    el.addEventListener('pointerdown', onDown);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
    // A new width (fonts loaded, phone turned) moves the tabs; follow them without animating.
    let width = el.offsetWidth;
    const resize =
      typeof ResizeObserver === 'undefined'
        ? null
        : new ResizeObserver(() => {
            if (el.offsetWidth === width) return;
            width = el.offsetWidth;
            snap();
          });
    resize?.observe(el);

    return () => {
      cancelAnimationFrame(s.frame);
      s.frame = 0;
      el.removeEventListener('pointermove', onMove);
      el.removeEventListener('pointerleave', onLeave);
      el.removeEventListener('pointerdown', onDown);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
      resize?.disconnect();
    };
  }, [container, blob, activeKey]);
}
