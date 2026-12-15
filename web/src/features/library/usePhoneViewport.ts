import { useSyncExternalStore } from 'react';
import { PHONE_QUERY, isPhoneViewport } from '../../lib/motion';

function subscribe(onChange: () => void): () => void {
  if (typeof window.matchMedia !== 'function') return () => undefined;
  const list = window.matchMedia(PHONE_QUERY);
  list.addEventListener('change', onChange);
  return () => list.removeEventListener('change', onChange);
}

/** Whether the viewport is laid out as a phone, following a resize or a turn of the device. */
export function usePhoneViewport(): boolean {
  return useSyncExternalStore(subscribe, isPhoneViewport, () => false);
}
