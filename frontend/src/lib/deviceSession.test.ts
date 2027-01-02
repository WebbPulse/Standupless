/**
 * One account's data in this browser: a sign out ends the session in every
 * tab, a tab that slept through it can store nothing afterwards, and signing
 * in deletes what other accounts left.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/** One tab's copy of the modules under test. */
const openTab = async () => {
  vi.resetModules();
  return {
    session: await import('./deviceSession'),
    searches: await import('./recentSearches'),
    issues: await import('./recentIssues'),
  };
};

/** Everything local storage holds, as one string. */
const stored = (): string =>
  JSON.stringify(Object.entries({ ...globalThis.localStorage }));

const SEARCH = { q: 'made up term', team: '', type: '', status: '' };
const ISSUE = {
  id: 'i-1',
  key: 'OPS-1',
  title: 'Made up title',
  team_id: 't-1',
  status_id: 's-1',
};

beforeEach(() => {
  globalThis.localStorage.clear();
  globalThis.sessionStorage.clear();
});

describe('a sign out in another tab', () => {
  it('ends the session here and refuses later writes', async () => {
    const front = await openTab();
    front.session.joinDeviceSession('u-1');
    const asleep = await openTab();
    asleep.session.joinDeviceSession('u-1');
    asleep.searches.recordRecentSearch('ws-1', 'u-1', SEARCH);
    asleep.issues.recordRecentIssue('ws-1', 'u-1', ISSUE);

    front.session.endDeviceSession();

    expect(asleep.session.isDeviceSessionCurrent()).toBe(false);
    asleep.searches.recordRecentSearch('ws-1', 'u-1', SEARCH);
    asleep.issues.recordRecentIssue('ws-1', 'u-1', ISSUE);
    expect(stored()).not.toContain('made up term');
    expect(stored()).not.toContain('Made up title');
  });

  it('is still noticed after the same account signs in again', async () => {
    const front = await openTab();
    front.session.joinDeviceSession('u-1');
    const asleep = await openTab();
    asleep.session.joinDeviceSession('u-1');

    front.session.endDeviceSession();
    front.session.joinDeviceSession('u-1');

    expect(asleep.session.isDeviceSessionCurrent()).toBe(false);
  });

  it('does not let the old tab take the browser back', async () => {
    const front = await openTab();
    front.session.joinDeviceSession('u-1');
    const asleep = await openTab();
    asleep.session.joinDeviceSession('u-1');
    front.session.endDeviceSession();
    front.session.joinDeviceSession('u-2');

    asleep.session.joinDeviceSession('u-1');

    expect(front.session.isDeviceSessionCurrent()).toBe(true);
    expect(front.session.mayStoreFor('u-1')).toBe(false);
    expect(asleep.session.leaveDeviceSession()).toBe(false);
    expect(front.session.isDeviceSessionCurrent()).toBe(true);
  });
});

describe('signing in', () => {
  it('shares one session between the tabs of one account', async () => {
    const first = await openTab();
    first.session.joinDeviceSession('u-1');
    const second = await openTab();
    second.session.joinDeviceSession('u-1');

    expect(first.session.isDeviceSessionCurrent()).toBe(true);
    expect(second.session.isDeviceSessionCurrent()).toBe(true);
  });

  it('deletes what other accounts left and keeps its own', async () => {
    const storage = globalThis.localStorage;
    storage.setItem('standupless.recentSearches.ws-1', 'old');
    storage.setItem('standupless.recentIssues.ws-1.u-1', 'theirs');
    storage.setItem('standupless.issueDrafts.ws-1.u-1', 'theirs');
    storage.setItem('standupless.issueDrafts.ws-1.u-2', 'mine');
    const tab = await openTab();

    tab.session.joinDeviceSession('u-2');

    expect(storage.getItem('standupless.recentSearches.ws-1')).toBeNull();
    expect(storage.getItem('standupless.recentIssues.ws-1.u-1')).toBeNull();
    expect(storage.getItem('standupless.issueDrafts.ws-1.u-1')).toBeNull();
    expect(storage.getItem('standupless.issueDrafts.ws-1.u-2')).toBe('mine');
  });

  it('forgets the last workspace when the account changes', async () => {
    const tab = await openTab();
    tab.session.joinDeviceSession('u-1');
    globalThis.localStorage.setItem('standupless-last-workspace', 'ops');

    tab.session.joinDeviceSession('u-2');

    expect(
      globalThis.localStorage.getItem('standupless-last-workspace')
    ).toBeNull();
  });
});

it('keeps unsent drafts through a sign out for the same account', async () => {
  const tab = await openTab();
  tab.session.joinDeviceSession('u-1');
  globalThis.localStorage.setItem('standupless.issueDrafts.ws-1.u-1', 'typed');

  tab.session.endDeviceSession();
  tab.session.joinDeviceSession('u-1');

  expect(
    globalThis.localStorage.getItem('standupless.issueDrafts.ws-1.u-1')
  ).toBe('typed');
});

describe('unsent drafts on a browser nobody is signed in on', () => {
  const NOW = Date.parse('2026-12-20T00:00:00Z');
  const outbox = (updatedAt: string): string =>
    JSON.stringify({ d1: { draft: null, updatedAt } });

  it('are deleted after a week and kept until then', async () => {
    const storage = globalThis.localStorage;
    storage.setItem(
      'standupless.issueDrafts.ws-1.u-1',
      outbox('2026-12-01T00:00:00Z')
    );
    storage.setItem(
      'standupless.issueDrafts.ws-2.u-1',
      outbox('2026-12-19T00:00:00Z')
    );
    storage.setItem('standupless.issueDrafts.ws-3.u-1', 'unreadable');
    storage.setItem('standupless.issueDraft.ws-1.u-1', '{}');
    const tab = await openTab();

    tab.session.expireDrafts(NOW);

    expect(Object.keys({ ...storage })).toEqual([
      'standupless.issueDrafts.ws-2.u-1',
    ]);
  });

  it('go with the account that was deleted', async () => {
    const storage = globalThis.localStorage;
    storage.setItem('standupless.issueDrafts.ws-1.u-1', 'theirs');
    storage.setItem('standupless.issueDrafts.ws-1.u-2', 'other');
    const tab = await openTab();

    tab.session.deleteDraftsOf('u-1');

    expect(Object.keys({ ...storage })).toEqual([
      'standupless.issueDrafts.ws-1.u-2',
    ]);
  });

  it('are deleted one by one from an outbox that also holds newer ones', async () => {
    const key = 'standupless.issueDrafts.ws-1.u-1';
    const recent = { draft: null, updatedAt: '2026-12-19T00:00:00Z' };
    globalThis.localStorage.setItem(
      key,
      JSON.stringify({
        old: { draft: null, updatedAt: '2026-12-01T00:00:00Z' },
        recent,
      })
    );
    const tab = await openTab();

    tab.session.expireDrafts(NOW);

    expect(JSON.parse(globalThis.localStorage.getItem(key) ?? '')).toEqual({
      recent,
    });
  });
});

it('refuses writes once the session entry is gone', async () => {
  const tab = await openTab();
  tab.session.joinDeviceSession('u-1');
  expect(tab.session.mayStoreFor('u-1')).toBe(true);

  globalThis.localStorage.clear();

  expect(tab.session.mayStoreFor('u-1')).toBe(false);
  expect(tab.session.isDeviceSessionCurrent()).toBe(false);
});

it('stores nothing after a sign out, even once the entry is gone', async () => {
  const tab = await openTab();
  tab.session.joinDeviceSession('u-1');
  tab.session.endDeviceSession();
  globalThis.localStorage.clear();

  expect(tab.session.mayStoreFor('u-1')).toBe(false);
});

it('gives up waiting writes when the account changes', async () => {
  const tab = await openTab();
  tab.session.joinDeviceSession('u-1');
  const waiting = tab.session.deviceSessionSignal();

  tab.session.joinDeviceSession('u-2');

  expect(waiting.aborted).toBe(true);
});

it('leaves a session started while this page loaded alone', async () => {
  const late = await openTab();
  const other = await openTab();
  other.session.joinDeviceSession('u-2');
  globalThis.localStorage.setItem('standupless.issueDrafts.ws-1.u-2', 'typed');

  late.session.joinDeviceSession('u-1');

  expect(late.session.isDeviceSessionCurrent()).toBe(false);
  expect(other.session.isDeviceSessionCurrent()).toBe(true);
  expect(
    globalThis.localStorage.getItem('standupless.issueDrafts.ws-1.u-2')
  ).toBe('typed');
});

it('does not end a newer session when nobody was signed in at load', async () => {
  const late = await openTab();
  const other = await openTab();
  other.session.joinDeviceSession('u-1');

  expect(late.session.endDeviceSession()).toBe(false);

  expect(other.session.isDeviceSessionCurrent()).toBe(true);
});

describe('with full local storage', () => {
  /** Makes every write fail, as a full storage does. */
  const fill = () =>
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('full', 'QuotaExceededError');
    });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('a new session works without saving', async () => {
    const before = await openTab();
    before.session.joinDeviceSession('u-1');
    before.session.endDeviceSession();
    const tab = await openTab();
    fill();

    tab.session.joinDeviceSession('u-2');

    expect(tab.session.isDeviceSessionCurrent()).toBe(true);
    expect(tab.session.mayStoreFor('u-2')).toBe(false);
  });

  it('a sign out still ends the other tabs', async () => {
    const one = await openTab();
    one.session.joinDeviceSession('u-1');
    const two = await openTab();
    two.session.joinDeviceSession('u-1');
    fill();

    one.session.endDeviceSession();

    expect(two.session.mayStoreFor('u-1')).toBe(false);
    expect(two.session.isDeviceSessionCurrent()).toBe(false);
  });
});

describe('with local storage blocked', () => {
  let stops: (() => void)[] = [];

  /** Opens a tab that listens for the others. */
  const openListening = async () => {
    const tab = await openTab();
    stops.push(tab.session.listenForSessions());
    return tab.session;
  };

  beforeEach(() => {
    stops = [];
    for (const method of ['getItem', 'setItem', 'removeItem'] as const) {
      vi.spyOn(Storage.prototype, method).mockImplementation(() => {
        throw new DOMException('blocked', 'SecurityError');
      });
    }
  });

  afterEach(() => {
    for (const stop of stops) stop();
    vi.restoreAllMocks();
  });

  it('a sign out reaches the other tabs by broadcast', async () => {
    const one = await openListening();
    const two = await openListening();
    one.joinDeviceSession('u-1');
    two.joinDeviceSession('u-1');
    expect(two.isDeviceSessionCurrent()).toBe(true);

    one.endDeviceSession();

    await vi.waitFor(() => {
      expect(two.isDeviceSessionCurrent()).toBe(false);
    });
  });

  it('tabs of one account do not end each other', async () => {
    const one = await openListening();
    const two = await openListening();
    const other = await openListening();
    one.joinDeviceSession('u-1');
    two.joinDeviceSession('u-1');
    other.joinDeviceSession('u-1');
    two.endDeviceSession();
    await vi.waitFor(() => {
      expect(other.isDeviceSessionCurrent()).toBe(false);
    });
    const next = await openListening();
    const last = await openListening();
    next.joinDeviceSession('u-2');
    last.joinDeviceSession('u-2');
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(next.isDeviceSessionCurrent()).toBe(true);
    expect(last.isDeviceSessionCurrent()).toBe(true);
  });
});
