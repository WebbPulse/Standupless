/** Reloads the page, in a module of its own so tests can watch for it. */

/** Hides what is on screen, then loads the current address again from the start. */
export const reloadPage = (): void => {
  document.documentElement.style.visibility = 'hidden';
  globalThis.location.reload();
};
