/**
 * Where the share page finds its token. A new link carries it in the fragment
 * and a link sent earlier carries it in the path. Either way the page moves it
 * into the history entry's state and clears the address, so the token stays out
 * of referrers and of anything that records the address, while a reload and the
 * back button still open the same link.
 */

/** The address the share page settles on, which names no token. */
export const SHARED_PATH = '/shared';

/** What the share page keeps on its history entry. */
export interface ShareTokenState {
  shareToken: string;
}

/**
 * Reads the token an address carries, preferring the fragment.
 *
 * @param hash - The location's fragment, with its `#`.
 * @param pathToken - The token from an older link's path.
 * @returns The token, or null when the address carries none.
 */
export const addressShareToken = (
  hash: string,
  pathToken: string | undefined
): string | null => {
  const token = hash.replace(/^#/, '') || (pathToken ?? '');
  return token === '' ? null : token;
};

/**
 * Reads the token back off a history entry.
 *
 * @param state - The location's state, which any page may have written.
 * @returns The token, or null when the state holds none.
 */
export const heldShareToken = (state: unknown): string | null => {
  if (typeof state !== 'object' || state === null) return null;
  if (!('shareToken' in state)) return null;
  const { shareToken } = state;
  return typeof shareToken === 'string' && shareToken !== ''
    ? shareToken
    : null;
};
