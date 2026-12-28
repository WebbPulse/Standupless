/**
 * Starts the session refresh of a workspace page while its bundle is still
 * downloading. An inline script the build puts at the top of the document
 * (`bootRefreshScript`) sends the same cookie-only `POST /api/auth/refresh`
 * the identity client would send once it had loaded, and the client's first
 * refresh takes that answer instead of asking again, so the cookie is still
 * spent once per load.
 *
 * Nothing is stored: the pending answer is held on the page's own global,
 * and dropped from it the moment the client takes it.
 */

/** A refresh the inline script sent, waiting for the identity client. */
export interface BootRefresh {
  /** The absolute URL it was sent to. */
  url: string;
  /** The answer, still in flight or already landed. */
  response: Promise<Response>;
}

declare global {
  interface Window {
    /** Set by the inline script, and removed by the first refresh to take it. */
    standuplessBootRefresh?: BootRefresh;
  }
}

/**
 * Settles as a pending answer does, or rejects as `fetch` would when the
 * caller's signal aborts first.
 *
 * @param response - The pending answer.
 * @param signal - The caller's abort signal.
 * @returns The answer.
 */
const untilAborted = (
  response: Promise<Response>,
  signal: AbortSignal | null | undefined
): Promise<Response> => {
  if (signal === null || signal === undefined) return response;
  return new Promise((resolve, reject) => {
    const abort = (): void => {
      reject(new DOMException('The refresh was aborted.', 'AbortError'));
    };
    if (signal.aborted) {
      abort();
      return;
    }
    signal.addEventListener('abort', abort, { once: true });
    response.then(resolve, reject).finally(() => {
      signal.removeEventListener('abort', abort);
    });
  });
};

/**
 * The `fetch` the identity client calls. The first refresh takes the answer
 * the inline script already asked for; everything else, and every later
 * refresh, goes to the network.
 *
 * @param input - The request target.
 * @param init - The request options.
 * @returns The response.
 */
export const bootRefreshFetch: typeof globalThis.fetch = (input, init) => {
  const early = window.standuplessBootRefresh;
  if (
    early === undefined ||
    init?.method !== 'POST' ||
    input instanceof Request ||
    String(input) !== early.url
  ) {
    return globalThis.fetch(input, init);
  }
  delete window.standuplessBootRefresh;
  return untilAborted(early.response, init.signal);
};
