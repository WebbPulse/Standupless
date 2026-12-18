/**
 * The reads a restored session boots from. Once the startup refresh lands, the
 * signed in profile and the caller's workspace list are read side by side, and
 * the list is written into the polled query cache under `WORKSPACES_KEY`. The
 * workspace pages then paint from it and start their workspace scoped reads at
 * once, rather than waiting a further round trip for a list read of their own.
 *
 * This module reaches the network only through the client it is handed, which
 * is the identity client's own, so it imports neither `./client` nor
 * `./identityClient` and adds no import cycle.
 */

import type { ApiClient } from '@webbpulse/api-client';
import { setPolledQueryData } from '@webbpulse/api-client/react';
import { WORKSPACES_KEY } from '../lib/queryKeys';
import type { UserRead } from '../types/Api';
import { UserReadSchema, WorkspaceListReadSchema } from './schemas.generated';

/**
 * Where the signed in profile is read from. Carries the `/api` prefix because
 * the configured base URL is stripped back to a bare origin.
 */
export const CURRENT_USER_PATH = '/api/users/me';

/** Where the boot read takes the caller's workspace list from, prefixed as above. */
export const BOOT_WORKSPACES_PATH = '/api/workspaces';

/**
 * Reads the caller's workspace list and seeds the polled query cache with it.
 * Never rejects: a failed or malformed read leaves the cache alone, so the
 * workspace pages read the list for themselves as they did before.
 *
 * @param client - The identity client's API client, which sends the session token.
 * @returns A promise that settles once the list is seeded or the read failed.
 */
const seedWorkspaces = async (client: ApiClient): Promise<void> => {
  try {
    const response = await client.get(BOOT_WORKSPACES_PATH, {
      parse: WorkspaceListReadSchema,
    });
    const workspaces = response.data.workspaces;
    if (Array.isArray(workspaces)) {
      setPolledQueryData(WORKSPACES_KEY, workspaces);
    }
  } catch {
    return;
  }
};

/**
 * The `loadUser` hook of the identity client: reads the signed in profile and,
 * in parallel, seeds the workspace list. It resolves once both have settled,
 * so the routes mount with the list already cached; the two reads run side by
 * side, so the wait is the slower of the two rather than their sum. A failed
 * profile read rejects as the default hook did; a failed list read does not.
 *
 * @param client - The identity client's API client, which sends the session token.
 * @returns The signed in user, or null when the profile read answered no body.
 * @throws The profile read's error, when it fails.
 */
export const loadBootSession = async (
  client: ApiClient
): Promise<UserRead | null> => {
  const workspaces = seedWorkspaces(client);
  try {
    const response = await client.get(CURRENT_USER_PATH, {
      parse: UserReadSchema.nullable(),
    });
    return response.data;
  } finally {
    await workspaces;
  }
};
