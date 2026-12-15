import { useEffect, useState } from 'react';

/** The current time, refreshed every `everyMs` while `active`, so "4 s ago" keeps counting between polls. */
export function useNow(active: boolean, everyMs = 1000): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    if (!active) return undefined;
    setNow(new Date());
    const timer = window.setInterval(() => setNow(new Date()), everyMs);
    return () => window.clearInterval(timer);
  }, [active, everyMs]);
  return now;
}
