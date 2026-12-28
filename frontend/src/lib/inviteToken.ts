/**
 * Where the join and invite pages find their token, and where it waits while
 * the visitor signs in. A new link carries it in the fragment and a link sent
 * earlier carries it in the query. Signing in leaves the page, sometimes for a
 * provider's own site, so the token is kept in this tab's session storage and
 * the return address names only the page.
 */

/** The parameter a link carries its token in. */
const TOKEN_PARAM = 'token';

/** Which page a waiting token belongs to. */
export type InviteTokenKind = 'join' | 'invite';

/** The session storage key each page's token waits under. */
export const INVITE_TOKEN_STORAGE_KEYS: Record<InviteTokenKind, string> = {
  join: 'standupless.joinToken',
  invite: 'standupless.inviteToken',
};

/**
 * Reads the token an address carries, preferring the fragment.
 *
 * @param hash - The location's fragment, with its `#`.
 * @param search - The location's query, with its `?`.
 * @returns The token, or null when the address carries none.
 */
export const addressInviteToken = (
  hash: string,
  search: string
): string | null => {
  const inFragment = new URLSearchParams(hash.slice(1)).get(TOKEN_PARAM);
  const token = inFragment || new URLSearchParams(search).get(TOKEN_PARAM);
  return token || null;
};

/**
 * Drops the token from a query, keeping every other parameter.
 *
 * @param search - The location's query, with its `?`.
 * @returns The query without the token, empty when nothing is left.
 */
export const withoutInviteToken = (search: string): string => {
  const params = new URLSearchParams(search);
  params.delete(TOKEN_PARAM);
  const rest = params.toString();
  return rest === '' ? '' : `?${rest}`;
};

/**
 * Keeps a token in this tab until the visitor is back from signing in.
 *
 * @param kind - The page the token belongs to.
 * @param token - The token to keep.
 */
export const keepInviteToken = (kind: InviteTokenKind, token: string): void => {
  try {
    globalThis.sessionStorage.setItem(INVITE_TOKEN_STORAGE_KEYS[kind], token);
  } catch {
    return;
  }
};

/**
 * Reads the token this tab is keeping.
 *
 * @param kind - The page asking.
 * @returns The token, or null when none is kept or storage is unavailable.
 */
export const keptInviteToken = (kind: InviteTokenKind): string | null => {
  try {
    return (
      globalThis.sessionStorage.getItem(INVITE_TOKEN_STORAGE_KEYS[kind]) || null
    );
  } catch {
    return null;
  }
};

/**
 * Drops the token this tab is keeping, once it has been used.
 *
 * @param kind - The page the token belongs to.
 */
export const dropInviteToken = (kind: InviteTokenKind): void => {
  try {
    globalThis.sessionStorage.removeItem(INVITE_TOKEN_STORAGE_KEYS[kind]);
  } catch {
    return;
  }
};
