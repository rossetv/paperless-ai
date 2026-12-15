/**
 * Loads a page chunk and recovers when it cannot be had.
 *
 * Leaving a screen while its chunk or stylesheet is still loading aborts the request, and a
 * deploy that replaced the files or a dropped network fails it too. Vite throws then, or hands
 * back no module, and the error screen would show. Instead the screen keeps its loader and, if
 * the page is still here a moment later (an abandoned load is gone by then), reloads once so
 * fresh files are fetched. A second failure within the cooldown is thrown as it is.
 */
const RELOAD_AFTER_MS = 1000;
const STILL_HERE_AFTER_MS = 4000;
const RELOADED_KEY = 'preload-reloaded-at';
const RELOAD_COOLDOWN_MS = 30_000;

export function recoverPageLoad<T>(load: () => Promise<T>): Promise<T> {
  return load()
    .then((module) => {
      if (module === undefined) throw new Error('The page file did not load');
      return module;
    })
    .catch((error: unknown) => {
      const failedAt = window.location.pathname;
      // Without a readable and writable mark a reload could loop for ever, so the error shows.
      try {
        const last = Number(window.sessionStorage.getItem(RELOADED_KEY) ?? 0);
        if (Date.now() - last < RELOAD_COOLDOWN_MS) throw error;
        window.sessionStorage.setItem(RELOADED_KEY, String(Date.now()));
      } catch {
        throw error;
      }
      return new Promise<T>((resolve, reject) => {
        window.setTimeout(() => {
          if (window.location.pathname === failedAt) {
            window.location.reload();
            // A reload that was called but left the page here (a cancelled leave prompt) must
            // not strand the loader: the error screen has its own Reload button.
            window.setTimeout(() => reject(error), STILL_HERE_AFTER_MS);
            return;
          }
          // The person moved on: reloading would cost them what they typed. React.lazy keeps
          // this promise for the session, so settle it by trying the file once more.
          try {
            window.sessionStorage.removeItem(RELOADED_KEY);
          } catch {
            // The mark only limits reloads; leaving it is harmless.
          }
          load().then(
            (module) => (module === undefined ? reject(error) : resolve(module)),
            () => reject(error),
          );
        }, RELOAD_AFTER_MS);
      });
    });
}
