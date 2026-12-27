/**
 * The names the local store lives under: one IndexedDB database per signed in
 * person, workspace and schema version, the lock that elects one tab to sync
 * it, and the channels its tabs talk on. A schema bump changes the database
 * name, so the old one is deleted and the store bootstraps again rather than
 * migrating.
 */

/** The shape version of what the store keeps. Bump it when a stored record changes shape. */
export const LOCAL_STORE_SCHEMA_VERSION = 1;

/** What every database, lock and channel the store uses starts with. */
export const LOCAL_STORE_PREFIX = 'standupless-store:';

/** The channel every tab listens on for a sign out wipe. */
export const LOCAL_STORE_WIPE_CHANNEL = `${LOCAL_STORE_PREFIX}wipe`;

/** The parts a store database name is made of. */
export interface LocalStoreName {
  /** The signed in person. */
  userId: string;
  /** The workspace the store copies. */
  workspaceId: string;
  /** The schema version the database was written under. */
  version: number;
}

/**
 * The database one person's copy of one workspace is stored in.
 *
 * @param userId - The signed in person.
 * @param workspaceId - The workspace copied.
 * @param version - The schema version, the current one unless given.
 * @returns The database name.
 */
export const localStoreName = (
  userId: string,
  workspaceId: string,
  version: number = LOCAL_STORE_SCHEMA_VERSION
): string =>
  `${LOCAL_STORE_PREFIX}${userId}:${workspaceId}:v${String(version)}`;

const NAME_PATTERN = /^standupless-store:([^:]+):([^:]+):v(\d+)$/;

/**
 * Reads the parts back out of a store database name.
 *
 * @param name - A database name.
 * @returns The parts, or null for a name the store did not write.
 */
export const parseLocalStoreName = (name: string): LocalStoreName | null => {
  const match = NAME_PATTERN.exec(name);
  if (match === null) return null;
  const [, userId, workspaceId, version] = match;
  if (userId === undefined || workspaceId === undefined) return null;
  return { userId, workspaceId, version: Number(version) };
};

/**
 * The lock whose holder is the one tab that syncs one person's copy of one workspace.
 *
 * @param userId - The signed in person.
 * @param workspaceId - The workspace copied.
 * @returns The lock name.
 */
export const leaderLockName = (userId: string, workspaceId: string): string =>
  `${LOCAL_STORE_PREFIX}${userId}:${workspaceId}`;

/**
 * The channel the tabs of one person's copy of one workspace pass changes on.
 *
 * @param userId - The signed in person.
 * @param workspaceId - The workspace copied.
 * @returns The channel name.
 */
export const changeChannelName = (
  userId: string,
  workspaceId: string
): string => `${LOCAL_STORE_PREFIX}${userId}:${workspaceId}:changes`;
