/**
 * What a restored session boots from. The token response that settles the
 * session embeds the signed in profile and, in its `boot` field, the caller's
 * workspace list; the list is written into the polled query cache under
 * `WORKSPACES_KEY`, so the workspace pages paint from it and start their
 * workspace scoped reads at once, with no profile or list read of their own.
 *
 * A token response without the profile falls back to `loadBootSession`, which
 * reads the profile and the workspace list side by side once the refresh lands.
 *
 * This module reaches the network only through the client it is handed, which
 * is the identity client's own, so it imports neither `./client` nor
 * `./identityClient` and adds no import cycle.
 */

import type { ApiClient } from '@webbpulse/api-client';
import {
  clearPolledQueryCache,
  setPolledQueryData,
} from '@webbpulse/api-client/react';
import { receiveBootData, type BootDataReceiver } from '@webbpulse/auth';
import { z } from 'zod';
import { WORKSPACES_KEY } from '../lib/queryKeys';
import type { UserRead } from '../types/Api';
import {
  UserReadSchema,
  WorkspaceListReadSchema,
  WorkspaceReadSchema,
} from './schemas.generated';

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

/**
 * The `boot` field a token response embeds. `workspaces` is the caller's list
 * as `GET /workspaces` answers it, absent when the server could not settle a
 * workspace's authentication policy without the session's sign-in, in which
 * case the workspace pages read the list themselves.
 */
export const SessionBootSchema = z.looseObject({
  workspaces: WorkspaceReadSchema.array().optional(),
});

/** The parsed `boot` field of a token response. */
export type SessionBoot = z.infer<typeof SessionBootSchema>;

/**
 * Seeds the polled query cache from a token response's boot data, so the
 * first render of the workspace pages reads no list of its own.
 *
 * @param boot - The parsed boot data.
 */
export const seedSessionBoot = (boot: SessionBoot): void => {
  if (boot.workspaces !== undefined) {
    setPolledQueryData(WORKSPACES_KEY, boot.workspaces);
  }
};

/**
 * Drops what {@link seedSessionBoot} wrote when the session ends, so a later
 * person signing in on this tab never paints from the previous one's list.
 * The polled cache has no per key removal, so the whole cache goes, which is
 * what a session ending calls for anyway.
 */
export const clearSessionBoot = (): void => {
  clearPolledQueryCache();
};

/**
 * The identity client's `bootData` receiver. A boot value that fails to parse
 * seeds nothing, and the workspace pages read the list themselves.
 *
 * @returns The receiver to pass as the client's `bootData`.
 */
export const sessionBootReceiver = (): BootDataReceiver =>
  receiveBootData({
    parse: SessionBootSchema,
    onBoot: seedSessionBoot,
    onError: () => undefined,
  });
