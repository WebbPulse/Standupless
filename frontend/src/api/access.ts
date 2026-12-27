/**
 * The M6 programmatic access routes: API keys, share links, and the three
 * anonymous reads a share token resolves.
 *
 * The anonymous reads go through a second client rather than the shared one.
 * `apiClient` is constructed with the identity auth provider, so every call it
 * makes attaches a bearer and refreshes once on a 401. A share must render the
 * same for everyone, so sending a signed-in reader's token would be both
 * pointless and a way for the page to depend on who is asking. The second
 * client keeps the same base URL, timeouts, retries and error envelope while
 * carrying no credential at all.
 */

import {
  ApiError,
  ApiNetworkError,
  createApiClient,
  type ApiClient,
} from '@webbpulse/api-client';
import { appConfig } from '../config/app';
import apiClient from './client';
import type {
  ApiKeyCreate,
  ApiKeyCreatedRead,
  ApiKeyListScope,
  ApiKeyRead,
  SharedIssueRead,
  SharedTargetRead,
  SharedViewPageRead,
  ShareLinkCreate,
  ShareLinkCreatedRead,
  ShareLinkListQuery,
  ShareLinkRead,
} from '../types/Api';
import {
  ApiKeyCreatedSchema,
  ApiKeyListReadSchema,
  ShareLinkCreatedSchema,
  ShareLinkListReadSchema,
  SharedIssueSchema,
  SharedTargetSchema,
  SharedViewPageSchema,
} from './schemas.generated';

/**
 * The client the `/shared` reads go through. Built without `auth` so no bearer
 * is ever attached and no refresh is ever attempted, and with `credentials`
 * omitted so no cookie rides along either, which is what keeps an anonymous
 * read anonymous even in a browser that holds a session.
 */
export const anonymousClient: ApiClient = createApiClient({
  baseUrl: appConfig.apiBaseUrl,
  credentials: 'omit',
  timeoutMs: 30000,
});

/** The route API keys are listed and minted on. */
export const apiKeysPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/api-keys`;

/** The route one API key is revoked through. */
export const apiKeyPath = (workspaceId: string, keyId: string): string =>
  `${apiKeysPath(workspaceId)}/${keyId}`;

/** The route share links are listed and minted on. */
export const shareLinksPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/share-links`;

/**
 * The route one share link is revoked through. It is named by `token_hash`
 * rather than by the token, because the hash is what a listing holds and the
 * token is deliberately what it does not.
 */
export const shareLinkPath = (workspaceId: string, tokenHash: string): string =>
  `${shareLinksPath(workspaceId)}/${tokenHash}`;

/** The route a share token resolves its target on. The token goes in the body. */
export const SHARED_TARGET_PATH = '/shared/target';

/** The route a share token reads its one issue from. The token goes in the body. */
export const SHARED_ISSUE_PATH = '/shared/issue';

/** The route a share token pages its one view from. The token goes in the body. */
export const SHARED_VIEW_PATH = '/shared/view';

type QueryBag = Record<string, string | number | boolean | undefined>;

const listOptions = (
  query: QueryBag,
  signal?: AbortSignal
): { query: QueryBag; signal?: AbortSignal } =>
  signal === undefined ? { query } : { query, signal };

const signalOptions = (
  signal?: AbortSignal
): { signal: AbortSignal } | undefined =>
  signal === undefined ? undefined : { signal };

/**
 * Lists API keys, newest first. `mine` is what any member may read; `workspace`
 * is refused to anyone who is not a workspace admin, so a page asks for it only
 * when it already knows the caller's role.
 */
export const listApiKeys = async (
  workspaceId: string,
  query: { scope?: ApiKeyListScope } = {},
  signal?: AbortSignal
): Promise<ApiKeyRead[]> => {
  const response = await apiClient.get<{ api_keys?: ApiKeyRead[] }>(
    apiKeysPath(workspaceId),
    { ...listOptions({ ...query }, signal), parse: ApiKeyListReadSchema }
  );
  const body = response.data;
  return Array.isArray(body?.api_keys) ? body.api_keys : [];
};

/**
 * Mints an API key. This is the only response that ever carries `secret`, so a
 * caller that discards the result has lost the key rather than merely the view
 * of it.
 */
export const createApiKey = async (
  workspaceId: string,
  body: ApiKeyCreate
): Promise<ApiKeyCreatedRead> => {
  const response = await apiClient.post<ApiKeyCreatedRead>(
    apiKeysPath(workspaceId),
    body,
    { parse: ApiKeyCreatedSchema }
  );
  return response.data;
};

/** Revokes an API key. Its owner or a workspace admin may do it. */
export const revokeApiKey = async (
  workspaceId: string,
  keyId: string
): Promise<void> => {
  await apiClient.delete(apiKeyPath(workspaceId, keyId));
};

/**
 * Lists share links, newest first. A guest sees only links onto teams they
 * can read, which the server decides, so the page sends no filter for it.
 */
export const listShareLinks = async (
  workspaceId: string,
  query: ShareLinkListQuery = {},
  signal?: AbortSignal
): Promise<ShareLinkRead[]> => {
  const response = await apiClient.get<{ share_links?: ShareLinkRead[] }>(
    shareLinksPath(workspaceId),
    { ...listOptions({ ...query }, signal), parse: ShareLinkListReadSchema }
  );
  const body = response.data;
  return Array.isArray(body?.share_links) ? body.share_links : [];
};

/**
 * Mints a share link. This is the only response that carries `token`, and the
 * only one whose `url` carries it too, so it is the one value worth copying.
 */
export const createShareLink = async (
  workspaceId: string,
  body: ShareLinkCreate
): Promise<ShareLinkCreatedRead> => {
  const response = await apiClient.post<ShareLinkCreatedRead>(
    shareLinksPath(workspaceId),
    body,
    { parse: ShareLinkCreatedSchema }
  );
  return response.data;
};

/** Revokes a share link by the hash a listing renders it under. */
export const revokeShareLink = async (
  workspaceId: string,
  tokenHash: string
): Promise<void> => {
  await apiClient.delete(shareLinkPath(workspaceId, tokenHash));
};

/** How many times a share read is tried again after a failure that may pass. */
const SHARED_READ_RETRIES = 2;

/** The wait before the first retry, in milliseconds. Each later one doubles. */
const SHARED_READ_RETRY_MS = 300;

/**
 * Runs one share read, trying again after a network failure, a 429 or a 5xx. The
 * client only retries a `GET` by itself. These are reads sent as a `POST` to
 * keep the token out of the address, so repeating one is safe.
 *
 * @param read - Sends the request.
 * @param signal - Aborts the read, after which nothing is tried again.
 * @param attempt - How many tries have already failed.
 * @returns The first answer that arrives.
 * @throws The last failure, or at once a refusal that a retry cannot change.
 */
const retryingRead = async <T>(
  read: () => Promise<T>,
  signal?: AbortSignal,
  attempt = 0
): Promise<T> => {
  try {
    return await read();
  } catch (error) {
    const passing =
      error instanceof ApiNetworkError ||
      (error instanceof ApiError &&
        (error.status === 429 || error.status >= 500));
    if (!passing || attempt >= SHARED_READ_RETRIES || signal?.aborted === true)
      throw error;
    await new Promise((resolve) => {
      setTimeout(resolve, SHARED_READ_RETRY_MS * 2 ** attempt);
    });
    return retryingRead(read, signal, attempt + 1);
  }
};

/**
 * Resolves a share token to what it points at. A token that does not resolve,
 * has expired or was revoked answers the same 404 in all three cases, so the
 * page cannot tell them apart and neither can a reader probing tokens.
 */
export const getSharedTarget = async (
  token: string,
  signal?: AbortSignal
): Promise<SharedTargetRead> => {
  const response = await retryingRead(
    () =>
      anonymousClient.post<SharedTargetRead>(
        SHARED_TARGET_PATH,
        { token },
        { ...signalOptions(signal), parse: SharedTargetSchema }
      ),
    signal
  );
  return response.data;
};

/** Reads the one issue a share token resolves to. */
export const getSharedIssue = async (
  token: string,
  signal?: AbortSignal
): Promise<SharedIssueRead> => {
  const response = await retryingRead(
    () =>
      anonymousClient.post<SharedIssueRead>(
        SHARED_ISSUE_PATH,
        { token },
        { ...signalOptions(signal), parse: SharedIssueSchema }
      ),
    signal
  );
  return response.data;
};

/**
 * Pages the issues a shared view selects, bounded by the one team the view
 * is scoped to. `limit` is 1 to 100 and defaults to 50 at the server.
 */
export const listSharedViewIssues = async (
  token: string,
  query: { cursor?: string; limit?: number } = {},
  signal?: AbortSignal
): Promise<SharedViewPageRead> => {
  const response = await retryingRead(
    () =>
      anonymousClient.post<SharedViewPageRead>(
        SHARED_VIEW_PATH,
        { token, ...query },
        { ...signalOptions(signal), parse: SharedViewPageSchema }
      ),
    signal
  );
  const body = response.data;
  return {
    issues: Array.isArray(body?.issues) ? body.issues : [],
    next_cursor: body?.next_cursor ?? null,
  };
};
