/**
 * Which account this browser's saved data belongs to, shared by every tab
 * through one local storage entry. Signing in names the account, and signing
 * out replaces the entry with one that names nobody, so a tab that was hidden,
 * frozen or offline at the time learns of it from the entry when it wakes
 * instead of depending on a message it may have missed. The same change is also
 * announced on a broadcast channel, for a browser whose local storage is full
 * or blocked.
 *
 * Local storage is read and written synchronously, so a writer that checks
 * {@link mayStoreFor} right before it writes cannot be overtaken by a sign out.
 */

import { z } from 'zod';
import { LAST_WORKSPACE_STORAGE_KEY } from './lastWorkspace';
import { clearTrail } from './issueTrail';
import { openBrowserChannel } from './localStore/channel';
import type { ChannelLike } from './localStore/types';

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

/** Where a tab keeps the last sign out it refused a first refresh for. */
const REFUSED_SIGN_OUT = 'standupless.refusedSignOut';

/** How long an unsent draft waits for its account to sign in again. */
const DRAFT_KEEP_MS = 7 * 24 * 60 * 60 * 1000;

/** The event this tab hears when it finds its session over. */
export const SESSION_OVER_EVENT = 'standupless:session-over';

const DeviceSessionSchema = z.object({
  owner: z.string().nullable(),
  id: z.string(),
  at: z.number().optional(),
});

/** One session of this browser: whose it is, and an id no other session has. */
type DeviceSession = z.infer<typeof DeviceSessionSchema>;

/** The session this tab joined, or null while it is signed out. */
let joined: DeviceSession | null = null;

/** Whether this tab outlived its session and can only reload. */
let over = false;

/** Aborts once the session this tab is in ends. */
let ending = new AbortController();

/**
 * The session the browser is in now.
 *
 * @returns The session, or null when the entry is missing or cannot be read.
 * @throws When local storage itself cannot be read.
 */
const readEntry = (): DeviceSession | null => {
  const raw = globalThis.localStorage.getItem(DEVICE_SESSION_STORAGE_KEY);
  if (raw === null) return null;
  try {
    const parsed = DeviceSessionSchema.safeParse(JSON.parse(raw));
    return parsed.success ? parsed.data : null;
  } catch {
    return null;
  }
};

/**
 * The session the browser is in now.
 *
 * @returns The session, or null when none was recorded or storage is unreadable.
 */
const readDeviceSession = (): DeviceSession | null => {
  try {
    return readEntry();
  } catch {
    return null;
  }
};

/**
 * Whether this tab has not yet refused the sign out an entry records. It says
 * so once for each sign out, so a wrong clock costs one reload at most.
 *
 * @param id - The entry's id.
 * @returns Whether it is the first time, false when the tab cannot remember.
 */
const isFirstRefusal = (id: string): boolean => {
  try {
    const storage = globalThis.sessionStorage;
    if (storage.getItem(REFUSED_SIGN_OUT) === id) return false;
    storage.setItem(REFUSED_SIGN_OUT, id);
    return storage.getItem(REFUSED_SIGN_OUT) === id;
  } catch {
    return false;
  }
};

/**
 * The id of the entry a page starts out knowing. A sign out written after the
 * page began loading is not known to it, since its first refresh may have been
 * sent before that.
 *
 * @param pageStart - When the page began loading, in epoch milliseconds.
 * @returns The id, or null for a missing entry or such a sign out.
 */
const knownAtStart = (pageStart: number): string | null => {
  const entry = readDeviceSession();
  if (entry === null) return null;
  const at = entry.at ?? 0;
  const endedSince = entry.owner === null && at > pageStart && at <= Date.now();
  return endedSince && isFirstRefusal(entry.id) ? null : entry.id;
};

/**
 * The id of the entry as this tab last knew it: when the page loaded, and
 * after each change of its own. Null stands for a missing entry. The page's
 * start is counted back from the clock, because `performance.timeOrigin` can
 * fall hours behind it once the computer has slept.
 */
let known: string | null = knownAtStart(
  Date.now() - globalThis.performance.now()
);

/** The channel this tab listens on, or null while it listens to none. */
let channel: ChannelLike | null = null;

/** The last session another tab announced while this tab was in none. */
let announced: DeviceSession | null = null;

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

/** Opens the channel sessions are announced on, or null where it is refused. */
const openSessionChannel = (): ChannelLike | null => {
  try {
    return openBrowserChannel(DEVICE_SESSION_STORAGE_KEY);
  } catch {
    return null;
  }
};

/**
 * Tells the other tabs about a session. It goes out on the channel this tab
 * listens on, since a tab never hears itself there.
 *
 * @param session - The session that started.
 */
const announce = (session: DeviceSession): void => {
  const open = channel ?? openSessionChannel();
  try {
    open?.post(session);
  } catch {
    return;
  } finally {
    if (open !== channel) open?.close();
  }
};

/**
 * Takes in what another tab announced. A tab in a session is over when it hears
 * of a sign out or another account. The same account is no news: where nothing
 * can be stored, each of its tabs announces a session of its own.
 *
 * @param message - What arrived.
 */
const hearSession = (message: unknown): void => {
  const parsed = DeviceSessionSchema.safeParse(message);
  if (!parsed.success) return;
  if (joined === null) announced = parsed.data;
  else if (parsed.data.owner !== joined.owner) declareSessionOver();
};

/**
 * Listens for sessions other tabs announce.
 *
 * @returns What stops listening.
 */
export const listenForSessions = (): (() => void) => {
  const opened = openSessionChannel();
  opened?.listen(hearSession);
  channel = opened;
  return () => {
    if (channel === opened) channel = null;
    opened?.close();
  };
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

/**
 * Starts a new session of this browser, which ends the one before it in every
 * tab. When storage is full the old entry is removed, which needs no space and
 * ends the old session just as well, and the saved history makes room for a
 * second try. Without an entry nothing is saved.
 *
 * @param owner - The account, or null for a browser nobody is signed in on.
 * @returns The session.
 */
const writeDeviceSession = (owner: string | null): DeviceSession => {
  const bytes = globalThis.crypto.getRandomValues(new Uint32Array(4));
  const session: DeviceSession = {
    owner,
    id: [...bytes].join('-'),
    at: Date.now(),
  };
  const write = (): boolean => {
    try {
      globalThis.localStorage.setItem(
        DEVICE_SESSION_STORAGE_KEY,
        JSON.stringify(session)
      );
      return true;
    } catch {
      return false;
    }
  };
  if (!write()) {
    removeEntries((key) => key === DEVICE_SESSION_STORAGE_KEY);
    removeEntries(isHistory);
    write();
  }
  announced = null;
  return session;
};

const OutboxSchema = z.record(
  z.string(),
  z.looseObject({ updatedAt: z.string() })
);

/**
 * An outbox without the drafts last changed too long ago.
 *
 * @param raw - The outbox as stored.
 * @param now - The current time in epoch milliseconds.
 * @returns What to store instead, or null when nothing readable is left.
 */
const withoutExpired = (raw: string | null, now: number): string | null => {
  try {
    const kept = Object.entries(
      OutboxSchema.parse(JSON.parse(raw ?? ''))
    ).filter(([, entry]) => now - Date.parse(entry.updatedAt) < DRAFT_KEEP_MS);
    return kept.length === 0 ? null : JSON.stringify(Object.fromEntries(kept));
  } catch {
    return null;
  }
};

/**
 * Deletes the unsent drafts nobody came back for within a week, for a browser
 * nobody is signed in on.
 *
 * @param now - The current time in epoch milliseconds.
 */
export const expireDrafts = (now: number = Date.now()): void => {
  removeEntries((key) => {
    if (key.startsWith(LEGACY_ISSUE_DRAFTS)) return true;
    if (!key.startsWith(ISSUE_DRAFTS)) return false;
    const storage = globalThis.localStorage;
    const raw = storage.getItem(key);
    const kept = withoutExpired(raw, now);
    if (kept !== null && kept !== raw) storage.setItem(key, kept);
    return kept === null;
  });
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
 * The account that signed in since this tab last knew the browser's session.
 *
 * @param current - The session the entry names.
 * @returns The account, or null when nobody did.
 */
const newerAccount = (current: DeviceSession | null): string | null =>
  current !== null && current.owner !== null && current.id !== known
    ? current.owner
    : (announced?.owner ?? null);

/**
 * Whether another tab signed out since this tab last knew the browser's
 * session. A refresh answered around then must not be used, or it would bring
 * the ended session back. A sign in made after it still counts.
 *
 * @returns Whether the browser's session ended and nobody signed in since.
 */
export const wasSignedOutElsewhere = (): boolean => {
  const current = readDeviceSession();
  if (current !== null && current.id !== known) return current.owner === null;
  return announced !== null && announced.owner === null;
};

/**
 * Joins the browser's session for the signed in account, starting one when the
 * browser is in another account's or in none. Everything in local storage that
 * belongs to another account is deleted, unsent drafts included, which also
 * cleans a browser an earlier version left data on. Does nothing when this tab
 * already joined one for the account, so a tab that missed a sign out never
 * revives its session. Writes still waiting for an account this tab was in
 * before are given up. When another account signed in while this page was
 * loading, its session is left alone and this tab is over.
 *
 * @param userId - The signed in account.
 */
export const joinDeviceSession = (userId: string): void => {
  if (over || userId === '' || joined?.owner === userId) return;
  const current = readDeviceSession();
  const newer = newerAccount(current);
  if (newer !== null && newer !== userId) {
    declareSessionOver();
    return;
  }
  if (joined !== null) abortWaiting();
  if (current?.owner === userId) {
    joined = current;
  } else {
    joined = writeDeviceSession(userId);
    announce(joined);
  }
  announced = null;
  known = readDeviceSession()?.id ?? null;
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
 * Whether the session this tab joined is still the browser's. An entry that has
 * gone missing since counts as a sign out. True for a tab that joined none, and
 * when storage cannot be read, since that shows nothing either way.
 *
 * @returns False once another tab signed out or signed in as someone else.
 */
export const isDeviceSessionCurrent = (): boolean => {
  if (over) return false;
  if (joined === null) return true;
  try {
    return (readEntry()?.id ?? null) === known;
  } catch {
    return true;
  }
};

/**
 * Whether an account's data may be written to this browser now. Call it right
 * before the write. The tab must have joined a session for the account and the
 * browser must still name that very session, so a signed out tab and a missing
 * or unreadable entry refuse the write.
 *
 * @param userId - The account the data belongs to.
 * @returns False while the browser is signed out or signed in as someone else.
 */
export const mayStoreFor = (userId: string): boolean => {
  if (over || joined === null) return false;
  return joined.owner === userId && readDeviceSession()?.id === joined.id;
};

/**
 * Ends the browser's session in every tab and deletes the titles and search
 * terms kept in local storage. Drafts that never reached the server are the
 * only copy of what was typed, so they stay for the same account to send and
 * are deleted when another account signs in. When someone signed in since this
 * tab last looked, their session is left alone and this tab is over.
 *
 * @returns Whether the session was ended, so its saved data should go too.
 */
export const endDeviceSession = (): boolean => {
  const current = readDeviceSession();
  if (over || newerAccount(current) !== null) {
    declareSessionOver();
    return false;
  }
  const wasKnown = joined !== null || current !== null;
  joined = null;
  abortWaiting();
  if (current?.owner !== null) {
    const ended = writeDeviceSession(null);
    if (wasKnown) announce(ended);
  }
  known = readDeviceSession()?.id ?? null;
  removeEntries(isHistory);
  clearTrail();
  return true;
};

/**
 * Leaves a session this tab found to be over. When the browser has since moved
 * on to another session, that one and its data are left alone and this tab is
 * over.
 *
 * @returns Whether this tab ended the browser's session, so its data should go too.
 */
export const leaveDeviceSession = (): boolean => {
  if (isDeviceSessionCurrent() && endDeviceSession()) return true;
  declareSessionOver();
  clearTrail();
  return false;
};

/**
 * Forgets the session this tab joined, as a page load does, for tests.
 *
 * @param pageStart - When the page began loading, in epoch milliseconds.
 */
export const resetDeviceSession = (pageStart: number = Date.now()): void => {
  joined = null;
  over = false;
  announced = null;
  known = knownAtStart(pageStart);
};
