/**
 * The change socket, the shared reads and the desktop notifications together
 * in a hidden tab: held changes come back as one read per count when the tab
 * is shown, and a new inbox row still notifies while it is hidden.
 */

import type React from 'react';
import { act, render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useInboxCount, useTriageSummary } from '../hooks/useSidebarData';
import { useDesktopNotifications } from '../hooks/useDesktopNotifications';
import type {
  InboxCountRead,
  NotificationRead,
  TriageSummaryRead,
  WorkspaceRead,
} from '../types/Api';
import {
  DESKTOP_NOTIFICATIONS_STORAGE_KEY,
  notifiedMarkKey,
} from './desktopNotifications';
import { RealtimeConnection, type SocketLike } from './realtime';

const getInboxCounts = vi.fn<() => Promise<InboxCountRead>>();
const getTriageSummary = vi.fn<() => Promise<TriageSummaryRead>>();
const listInbox =
  vi.fn<
    () => Promise<{ notifications: NotificationRead[]; next_cursor: null }>
  >();

vi.mock('@webbpulse/auth/react', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useQueryAuth: () => ({}),
}));

vi.mock('../hooks/useAuth', () => ({ useAuth: () => ({ user: null }) }));

vi.mock('../api/triage', () => ({
  getTriageSummary: () => getTriageSummary(),
}));

vi.mock('../api/views', () => ({
  getInboxCounts: () => getInboxCounts(),
  listInbox: () => listInbox(),
  listViews: () => Promise.resolve([]),
}));

const shown: string[] = [];

/** A stand-in for the browser's Notification constructor. */
class FakeNotification {
  static permission: NotificationPermission = 'granted';
  onclick: (() => void) | null = null;
  close = vi.fn();

  constructor(title: string) {
    shown.push(title);
  }
}

/** The unread row a hidden tab should notify about. */
const ROW: NotificationRead = {
  notification_id: 'n2',
  workspace_id: 'ws',
  kind: 'commented',
  issue_id: 'issue-2',
  issue_key: 'ENG-2',
  issue_title: 'Fix the login page',
  team_id: 'team',
  comment_id: null,
  actor_id: 'u-2',
  actor_name: 'Olive',
  unread: true,
  summary: 'Olive commented',
  created_at: '2026-10-25T10:00:02Z',
  expires_at: 1798761600,
};

/** The sidebar's two counts and the notifier, as the workspace mounts them. */
const Harness: React.FC<{ id: string }> = ({ id }) => {
  useInboxCount(id);
  useTriageSummary(id);
  useDesktopNotifications({ id, slug: 'acme' } as WorkspaceRead);
  return null;
};

/** Advances the clock with React's updates applied. */
const advance = (ms: number): Promise<void> =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });

/** Hides or shows the tab. */
const setVisibility = (state: DocumentVisibilityState): void => {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue(state);
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
};

describe('a hidden tab', () => {
  let socket: SocketLike;
  let connection: RealtimeConnection;

  /** Mounts the reads for a workspace and opens its socket. */
  const open = async (id: string): Promise<void> => {
    render(
      <MemoryRouter>
        <Harness id={id} />
      </MemoryRouter>
    );
    connection = new RealtimeConnection({
      url: 'wss://realtime.example/staging',
      workspaceId: id,
      getToken: () => Promise.resolve('tok'),
      createSocket: () => {
        socket = {
          readyState: 1,
          onopen: null,
          onmessage: null,
          onclose: null,
          onerror: null,
          send: vi.fn(),
          close: vi.fn(),
        };
        return socket;
      },
      heartbeatMs: 3_600_000,
    });
    connection.start();
    await advance(0);
    socket.onopen?.({});
    await advance(0);
  };

  /** Delivers one issue change for a workspace. */
  const change = (id: string): void =>
    socket.onmessage?.({
      data: JSON.stringify({
        type: 'change',
        kind: 'issue',
        id: 'iss-1',
        action: 'updated',
        workspace_id: id,
        team_id: 'team',
      }),
    });

  beforeEach(() => {
    vi.useFakeTimers();
    shown.length = 0;
    getInboxCounts.mockReset().mockResolvedValue({
      unread: 1,
      badge: 1,
    });
    getTriageSummary.mockReset().mockResolvedValue({ teams: [] });
    listInbox
      .mockReset()
      .mockResolvedValue({ notifications: [], next_cursor: null });
    vi.stubGlobal('Notification', FakeNotification);
    globalThis.localStorage.clear();
    vi.spyOn(document, 'hasFocus').mockReturnValue(false);
  });

  afterEach(() => {
    connection.stop();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it('reads each count once on return, however many changes it held', async () => {
    await open('ws-held');
    expect(getInboxCounts).toHaveBeenCalledTimes(1);
    expect(getTriageSummary).toHaveBeenCalledTimes(1);
    setVisibility('hidden');
    for (let index = 0; index < 20; index += 1) {
      change('ws-held');
      await advance(15_000);
    }
    expect(getInboxCounts).toHaveBeenCalledTimes(1);
    expect(getTriageSummary).toHaveBeenCalledTimes(1);
    setVisibility('visible');
    await advance(5_000);
    expect(getInboxCounts).toHaveBeenCalledTimes(2);
    expect(getTriageSummary).toHaveBeenCalledTimes(2);
  });

  it('still shows a desktop notification for a new inbox row', async () => {
    globalThis.localStorage.setItem(DESKTOP_NOTIFICATIONS_STORAGE_KEY, 'on');
    globalThis.localStorage.setItem(
      notifiedMarkKey('ws-notify'),
      JSON.stringify({ id: 'n1', at: '2026-10-25T10:00:01Z' })
    );
    await open('ws-notify');
    setVisibility('hidden');
    getInboxCounts.mockResolvedValue({ unread: 2, badge: 2 });
    listInbox.mockResolvedValue({ notifications: [ROW], next_cursor: null });
    change('ws-notify');
    await advance(5_000);
    expect(shown).toEqual(['ENG-2 Fix the login page']);
    expect(getTriageSummary).toHaveBeenCalledTimes(1);
  });
});
