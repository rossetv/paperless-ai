import React from 'react';

/**
 * Dispatched on `window` before signing out, cancelable, with `detail.proceed` to sign out after
 * all. A screen holding unsaved work cancels it, asks, and calls `proceed` if the person goes on.
 * The sign-out ends the session before it navigates, so a navigation blocker alone would ask too
 * late.
 */
export const SIGN_OUT_REQUEST = 'paperless:sign-out-request';

export interface SignOutRequestDetail {
  proceed: () => void;
}

/** While `active`, hold back each sign-out request and hand its `proceed` to `onHeld`. */
export function useSignOutGuard(active: boolean, onHeld: (proceed: () => void) => void): void {
  const onHeldRef = React.useRef(onHeld);
  React.useEffect(() => {
    onHeldRef.current = onHeld;
  });

  React.useEffect(() => {
    if (!active) return undefined;
    const hold = (event: Event): void => {
      const proceed = (event as CustomEvent<Partial<SignOutRequestDetail> | null>).detail?.proceed;
      if (typeof proceed !== 'function') return;
      event.preventDefault();
      onHeldRef.current(proceed);
    };
    window.addEventListener(SIGN_OUT_REQUEST, hold);
    return () => window.removeEventListener(SIGN_OUT_REQUEST, hold);
  }, [active]);
}

/**
 * Ask any screen holding unsaved work before signing out: runs `signOut` now, or later through
 * the `proceed` a holding screen calls.
 */
export function requestSignOut(signOut: () => void): void {
  const request = new CustomEvent<SignOutRequestDetail>(SIGN_OUT_REQUEST, {
    cancelable: true,
    detail: { proceed: signOut },
  });
  if (window.dispatchEvent(request)) signOut();
}
