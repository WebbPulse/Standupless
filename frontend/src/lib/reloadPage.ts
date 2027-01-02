/** Reloads the page, in a module of its own so tests can watch for it. */

/** Keeps a page with unsaved text from asking whether to leave. */
const leaveUnasked = (event: Event): void => {
  event.stopImmediatePropagation();
};

/**
 * Hides what is on screen, then loads the current address again from the start.
 * The page cannot ask to stay, since staying would leave a hidden page that
 * belongs to a session already over.
 */
export const reloadPage = (): void => {
  globalThis.addEventListener('beforeunload', leaveUnasked, { capture: true });
  document.documentElement.style.visibility = 'hidden';
  globalThis.location.reload();
};
