import { useEffect, useState } from 'react';

/** Scrolled less than this from the top, the nav always shows. */
const TOP = 24;
/** The nav steps aside only once reading is under way. */
const START = 40;
/** Scroll smaller than this either way is jitter, not a change of direction. */
const JITTER = 2;

/**
 * Whether the nav should step aside: while `enabled`, scrolling down hides it
 * and scrolling up, or coming back near the top, brings it back.
 */
export function useNavAway(enabled: boolean): boolean {
  const [away, setAway] = useState(false);
  const [wasEnabled, setWasEnabled] = useState(enabled);
  if (enabled !== wasEnabled) {
    setWasEnabled(enabled);
    if (!enabled) setAway(false);
  }

  useEffect(() => {
    if (!enabled) return undefined;
    let last = window.scrollY;
    const onScroll = (): void => {
      const y = window.scrollY;
      if (y < TOP || y < last - JITTER) setAway(false);
      else if (y > last + JITTER && y > START) setAway(true);
      last = y;
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => window.removeEventListener('scroll', onScroll);
  }, [enabled]);

  return away;
}
