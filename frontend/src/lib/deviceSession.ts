/**
 * Which account this browser's saved data belongs to, shared by every tab
 * through one local storage entry. Signing in names the account, and signing
 * out replaces the entry with one that names nobody, so a tab that was hidden,
 * frozen or offline at the time learns of it from the entry when it wakes
 * instead of depending on a message it may have missed.
 *
 * Local storage is read and written synchronously, so a writer that checks
 * {@link mayStoreFor} right before it writes cannot be overtaken by a sign out.
 */

import { z } from 'zod';
import { LAST_WORKSPACE_STORAGE_KEY } from './lastWorkspace';
import { clearTrail } from './issueTrail';

/** Where the browser's current session is named. */
export const DEVICE_SESSION_STORAGE_KEY = 'standupless.deviceSession';

/** What the recently opened issue lists' storage keys start with. */
const RECENT_ISSUES = 'standupless.recentIssues.';

/** What the recent search lists' storage keys start with. */
const RECENT_SEARCHES = 'standupless.recentSearches.';

/** What the keys of issue drafts still waiting to be sent start with. */
const ISSUE_DRAFTS = 'standupless.issueDrafts.';

/** What the earlier single draft's keys start with, unused since October 2026. */
const LEGACY_ISSUE_DRAFTS = 'standupless.issueDraft.';

/** What the marks of the last row notified about start with. */
const NOTIFIED_MARKS = 'standupless.desktopNotifications.last.';

/** How long an unsent draft waits for its account to sign in again. */
const DRAFT_KEEP_MS = 7 * 24 * 60 * 60 * 1000;

/** The event this tab hears when it finds its session over. */
export const SESSION_OVER_EVENT = 'standupless:session-over';

const DeviceSessionSchema = z.object({
  owner: z.string().nullable(),
  id: z.string(),
});

/** One session of this browser: whose it is, and an id no other session has. */
type DeviceSession = z.infer<typeof DeviceSessionSchema>;

/** The session this tab joined, or null while it is signed out. */
let joined: DeviceSession | null = null;

/** Whether this tab outlived its session and can only reload. */
let over = false;

/** Aborts once the session this tab is in ends. */
let ending = new AbortController();

/** Gives up every write this tab still has waiting. */
const abortWaiting = (): void => {
  ending.abort();
  ending = new AbortController();
};

/**
 * A signal that aborts when the tab's session ends, so a write waiting out a
 * rate limit is never sent for whoever signs in next.
 *
 * @returns The signal.
 */
export const deviceSessionSignal = (): AbortSignal => ending.signal;

/**
 * The account this tab joined the browser's session for.
 *
 * @returns The account, or null while the tab is signed out.
 */
export const joinedAccount = (): string | null => joined?.owner ?? null;

/** Marks this tab's session as over, so it sends and stores nothing until it reloads. */
export const declareSessionOver = (): void => {
  if (over) return;
  over = true;
  abortWaiting();
  globalThis.dispatchEvent(new Event(SESSION_OVER_EVENT));
};

/**
 * The session the browser is in now.
 *
 * @returns The session, or null when none was recorded or storage is unreadable.
 */
const readDeviceSession = (): DeviceSession | null => {
  try {
    const raw = globalThis.localStorage.getItem(DEVICE_SESSION_STORAGE_KEY);
    if (raw === null) return null;
    const parsed = DeviceSessionSchema.safeParse(JSON.parse(raw));
    return parsed.success ? parsed.data : null;
  } catch {
    return null;
  }
};

/**
 * Starts a new session of this browser, which ends the one before it in every tab.
 *
 * @param owner - The account, or null for a browser nobody is signed in on.
 * @returns The session.
 */
const writeDeviceSession = (owner: string | null): DeviceSession => {
  const bytes = globalThis.crypto.getRandomValues(new Uint32Array(4));
  const session: DeviceSession = { owner, id: [...bytes].join('-') };
  try {
    globalThis.localStorage.setItem(
      DEVICE_SESSION_STORAGE_KEY,
      JSON.stringify(session)
    );
  } catch {
    return session;
  }
  return session;
};

/**
 * Removes every local storage entry a test accepts.
 *
 * @param isDoomed - Whether the entry under a key goes.
 */
const removeEntries = (isDoomed: (key: string) => boolean): void => {
  try {
    const storage = globalThis.localStorage;
    const keys = Array.from({ length: storage.length }, (_, index) =>
      storage.key(index)
    );
    for (const key of keys) {
      if (key !== null && isDoomed(key)) storage.removeItem(key);
    }
  } catch {
    return;
  }
};

/** Whether a key holds issue titles or search terms someone left behind. */
const isHistory = (key: string): boolean =>
  key.startsWith(RECENT_ISSUES) || key.startsWith(RECENT_SEARCHES);

/** Whether a key holds issue drafts still waiting to be sent. */
const isDraft = (key: string): boolean =>
  key.startsWith(ISSUE_DRAFTS) || key.startsWith(LEGACY_ISSUE_DRAFTS);

const OutboxDatesSchema = z.record(
  z.string(),
  z.object({ updatedAt: z.string() })
);

/** Whether an outbox was last changed too long ago to keep, or cannot be read. */
const isExpiredOutbox = (raw: string | null, now: number): boolean => {
  try {
    const parsed = OutboxDatesSchema.safeParse(JSON.parse(raw ?? ''));
    return (
      !parsed.success ||
      !Object.values(parsed.data).some(
        (entry) => now - Date.parse(entry.updatedAt) < DRAFT_KEEP_MS
      )
    );
  } catch {
    return true;
  }
};

/**
 * Deletes the unsent drafts nobody came back for within a week, for a browser
 * nobody is signed in on.
 *
 * @param now - The current time in epoch milliseconds.
 */
export const expireDrafts = (now: number = Date.now()): void => {
  removeEntries(
    (key) =>
      key.startsWith(LEGACY_ISSUE_DRAFTS) ||
      (key.startsWith(ISSUE_DRAFTS) &&
        isExpiredOutbox(globalThis.localStorage.getItem(key), now))
  );
};

/**
 * Deletes one account's unsent drafts, for an account that was deleted.
 *
 * @param userId - The account.
 */
export const deleteDraftsOf = (userId: string): void => {
  if (userId === '') return;
  removeEntries((key) => isDraft(key) && key.endsWith(`.${userId}`));
};

/**
 * Joins the browser's session for the signed in account, starting one when the
 * browser is in another account's or in none. Everything in local storage that
 * belongs to another account is deleted, unsent drafts included, which also
 * cleans a browser an earlier version left data on. Does nothing when this tab
 * already joined one for the account, so a tab that missed a sign out never
 * revives its session.
 *
 * @param userId - The signed in account.
 */
export const joinDeviceSession = (userId: string): void => {
  if (over || userId === '' || joined?.owner === userId) return;
  const current = readDeviceSession();
  joined = current?.owner === userId ? current : writeDeviceSession(userId);
  const mine = `.${userId}`;
  removeEntries(
    (key) => (isHistory(key) || isDraft(key)) && !key.endsWith(mine)
  );
  if (typeof current?.owner === 'string' && current.owner !== userId) {
    removeEntries(
      (key) =>
        key === LAST_WORKSPACE_STORAGE_KEY || key.startsWith(NOTIFIED_MARKS)
    );
    clearTrail();
  }
};

/**
 * Whether the session this tab joined is still the browser's. True for a tab
 * that joined none, and when the entry is missing or unreadable, since neither
 * shows that anyone signed out.
 *
 * @returns False once another tab signed out or signed in as someone else.
 */
export const isDeviceSessionCurrent = (): boolean => {
  if (over) return false;
  if (joined === null) return true;
  const current = readDeviceSession();
  return current === null || current.id === joined.id;
};

/**
 * Whether an account's data may be written to this browser now. Call it right
 * before the write. A tab that joined a session needs the browser to still
 * name that very session, so a missing or unreadable entry refuses the write.
 *
 * @param userId - The account the data belongs to.
 * @returns False while the browser is signed out or signed in as someone else.
 */
export const mayStoreFor = (userId: string): boolean => {
  if (over) return false;
  const current = readDeviceSession();
  if (joined === null) return current === null || current.owner === userId;
  return joined.owner === userId && current?.id === joined.id;
};

/**
 * Ends the browser's session in every tab and deletes the titles and search
 * terms kept in local storage. Drafts that never reached the server are the
 * only copy of what was typed, so they stay for the same account to send and
 * are deleted when another account signs in.
 */
export const endDeviceSession = (): void => {
  joined = null;
  abortWaiting();
  if (readDeviceSession()?.owner !== null) writeDeviceSession(null);
  removeEntries(isHistory);
  clearTrail();
};

/**
 * Leaves a session this tab found to be over. When the browser has since moved
 * on to another session, that one and its data are left alone.
 *
 * @returns Whether this tab ended the browser's session, so its data should go too.
 */
export const leaveDeviceSession = (): boolean => {
  const isOurs =
    joined === null && !over
      ? typeof readDeviceSession()?.owner !== 'string'
      : isDeviceSessionCurrent();
  if (isOurs) {
    endDeviceSession();
    return true;
  }
  if (joined !== null) declareSessionOver();
  clearTrail();
  return false;
};

/** Forgets the session this tab joined, for tests. */
export const resetDeviceSession = (): void => {
  joined = null;
  over = false;
};
