/**
 * A long list stays where the reader scrolls it, on My Issues and on a team's
 * list alike: a row focused by the pointer or by the keyboard does not pull
 * the view back once it is scrolled far away, while moving the focus with `j`
 * and `k` still brings the focused row into view.
 */

import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import type React from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../../api/issues';
import { TeamDisplayDefaultsReadSchema } from '../../../api/schemas.generated';
import MyIssues from '../../../pages/issues/MyIssues';
import type { IssueListRead, StatusRead, TeamRead } from '../../../types/Api';
import { installFakeIntersectionObserver } from '../../../test/intersection';
import ShortcutProvider from '../../shortcuts/ShortcutProvider';
import { PeekProvider } from '../../workspace/PeekPane';
import TeamIssuesPage from './TeamIssuesPage';

/** The team whose issues both pages list. */
const TEAM: TeamRead = {
  id: 'team-1',
  workspace_id: 'ws-1',
  name: 'Engineering',
  key_prefix: 'ENG',
  description: null,
  estimate_scale: 'off',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
  role: 'member',
};

/** The team's one status. */
const STATUSES: StatusRead[] = [
  { id: 'st-todo', name: 'Todo', category: 'unstarted', position: 0 },
];

/** How many issues the list holds. */
const ISSUE_COUNT = 80;

/** One row's height in pixels. */
const ROW = 36;

/** The viewport's height in pixels, twenty rows. */
const VIEWPORT = 720;

/**
 * A time counted back from a fixed one, so earlier issues list first.
 *
 * @param minutes - How many minutes back.
 * @returns The ISO time.
 */
const minutesBefore = (minutes: number): string =>
  new Date(Date.UTC(2026, 11, 1) - minutes * 60_000).toISOString();

/** The list's one page of issues, in number order. */
const PAGE: IssueListRead = {
  issues: Array.from({ length: ISSUE_COUNT }, (_, index): OrderedIssueRead => ({
    id: `iss-${String(index + 1)}`,
    workspace_id: 'ws-1',
    team_id: TEAM.id,
    key: `ENG-${String(index + 1)}`,
    number: index + 1,
    title: `Issue ${String(index + 1)}`,
    body: null,
    status_id: 'st-todo',
    priority: 'none',
    assignee_id: 'user-1',
    label_ids: [],
    estimate: null,
    start_date: null,
    due_date: null,
    parent_id: null,
    cycle_id: null,
    project_id: null,
    progress: { total: 0, completed: 0 },
    created_by: 'user-1',
    created_at: minutesBefore(index),
    updated_at: minutesBefore(index),
  })),
  next_cursor: null,
};

vi.mock('../../../api/issues', async () => {
  const actual = await vi.importActual<typeof import('../../../api/issues')>(
    '../../../api/issues'
  );
  return { ...actual, listIssues: () => Promise.resolve(PAGE) };
});

vi.mock('../../../api/teams', async () => {
  const actual =
    await vi.importActual<typeof import('../../../api/teams')>(
      '../../../api/teams'
    );
  return {
    ...actual,
    getDisplayDefaults: () =>
      Promise.resolve(
        TeamDisplayDefaultsReadSchema.parse({
          team_id: TEAM.id,
          list_display: null,
          board_display: null,
        })
      ),
    listTeams: () => Promise.resolve([TEAM]),
    listTeamConfigs: () =>
      Promise.resolve([
        {
          team_id: TEAM.id,
          statuses: STATUSES,
          labels: [],
          members: [],
          cycles: [],
        },
      ]),
    listStatuses: () => Promise.resolve(STATUSES),
    listLabels: () => Promise.resolve([]),
    listTeamMembers: () => Promise.resolve([]),
  };
});

vi.mock('../../../api/planning', () => ({
  listProjects: () => Promise.resolve({ projects: [], next_cursor: null }),
  listCycles: () => Promise.resolve({ cycles: [], next_cursor: null }),
}));

vi.mock('../../../api/views', async () => {
  const actual =
    await vi.importActual<typeof import('../../../api/views')>(
      '../../../api/views'
    );
  return { ...actual, listViews: () => Promise.resolve([]) };
});

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

vi.mock('../../../hooks/useAuth', () => ({
  useAuth: () => ({
    isAuthenticated: true,
    user: { id: 'user-1', email: 'me@example.com' },
    isLoading: false,
    isBusy: false,
  }),
}));

vi.mock('../../../hooks/useWorkspace', () => ({
  useWorkspace: () => ({
    workspace: { id: 'ws-1', slug: 'mine', role: 'member' },
    isLoading: false,
    notFound: false,
    error: null,
  }),
}));

vi.mock('../../../hooks/useTeam', () => ({
  useTeam: () => ({
    team: TEAM,
    teams: [TEAM],
    workspaceId: 'ws-1',
    isLoading: false,
    notFound: false,
    error: null,
    refetch: () => Promise.resolve(),
  }),
}));

vi.mock('../../../hooks/useSubTeamRollUp', () => ({
  useSubTeamRollUp: () => ({
    subTeams: [],
    rollUp: false,
    toggle: () => undefined,
  }),
}));

vi.mock('../../workspace/WorkspaceShell', () => ({
  default: ({ children }: { children?: React.ReactNode }) => (
    <div>{children}</div>
  ),
}));

/** How far the reader has scrolled the list, in pixels. */
let scrollTop = 0;

/**
 * A box at the given top edge and height.
 *
 * @param top - Its top edge against the viewport.
 * @param height - Its height.
 * @returns The box.
 */
const box = (top: number, height: number): DOMRect =>
  new DOMRect(0, top, 800, height);

/**
 * How many rows tall one piece of the list is.
 *
 * @param piece - A row, or a gap holding rows open.
 * @returns The rows it stands for.
 */
const rowsIn = (piece: Element): number =>
  Number(piece.getAttribute('data-window-gap') ?? 1);

/**
 * Where an element sits, for a page whose only layout is its list of rows.
 *
 * @param element - The element measured.
 * @returns Its box.
 */
const measure = (element: Element): DOMRect => {
  const list = element.tagName === 'UL' ? element : element.closest('ul');
  const pieces = [
    ...(list?.querySelectorAll('[data-row-id], [data-window-gap]') ?? []),
  ];
  if (pieces.length === 0) return box(0, 0);
  const total = (held: Element[]): number =>
    held.reduce((sum, piece) => sum + rowsIn(piece), 0) * ROW;
  if (element === list) return box(-scrollTop, total(pieces));
  const at = pieces.indexOf(element);
  if (at < 0) return box(0, 0);
  return box(total(pieces.slice(0, at)) - scrollTop, rowsIn(element) * ROW);
};

/** Lets two frames pass, so a measurement and what follows it both run. */
const settle = async (): Promise<void> => {
  for (let frame = 0; frame < 2; frame += 1) {
    await act(
      () =>
        new Promise<void>((resolve) => {
          requestAnimationFrame(() => {
            resolve();
          });
        })
    );
  }
};

/**
 * Scrolls the page as the reader would.
 *
 * @param rows - The row to put at the top of the viewport.
 */
const scrollToRow = async (rows: number): Promise<void> => {
  scrollTop = rows * ROW;
  fireEvent.scroll(window);
  await settle();
};

/**
 * One drawn row.
 *
 * @param n - The issue's number.
 * @returns The row.
 * @throws Error when the row is not drawn.
 */
const row = (n: number): Element => {
  const found = document.querySelector(`[data-row-id="iss-${String(n)}"]`);
  if (found === null) throw new Error(`row ${String(n)} is not drawn`);
  return found;
};

/**
 * Whether a row is drawn wholly inside the viewport.
 *
 * @param n - The issue's number.
 * @returns True when the reader can see it.
 */
const inView = (n: number): boolean => {
  const { top, bottom } = measure(row(n));
  return top >= 0 && bottom <= VIEWPORT;
};

/** The pages that list issues, and where each opens. */
const PAGES = [
  { name: 'My Issues', path: '/w/mine/issues?group=none' },
  { name: 'a team issue list', path: '/w/mine/team/ENG?group=none' },
];

/**
 * Opens a page and waits until its long list is windowed.
 *
 * @param path - Where the page opens.
 */
const open = async (path: string): Promise<void> => {
  render(
    <MemoryRouter initialEntries={[path]}>
      <ShortcutProvider>
        <PeekProvider>
          <Routes>
            <Route path="/w/:slug/issues" element={<MyIssues />} />
            <Route
              path="/w/:slug/team/:keyPrefix"
              element={<TeamIssuesPage layout="list" />}
            />
          </Routes>
        </PeekProvider>
      </ShortcutProvider>
    </MemoryRouter>
  );
  await screen.findByText('Issue 1');
  await waitFor(() => {
    expect(document.querySelector('[data-window-gap]')).not.toBeNull();
  });
  await settle();
};

beforeEach(() => {
  scrollTop = 0;
  clearPolledQueryCache();
  globalThis.localStorage.clear();
  installFakeIntersectionObserver();
  vi.stubGlobal('innerHeight', VIEWPORT);
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(
    function (this: Element) {
      return measure(this);
    }
  );
  Element.prototype.scrollIntoView = function (this: Element) {
    const { top, bottom } = measure(this);
    if (top < 0) scrollTop += top;
    else if (bottom > VIEWPORT) scrollTop += bottom - VIEWPORT;
    fireEvent.scroll(window);
  };
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(Element.prototype, 'scrollIntoView');
  clearPolledQueryCache();
});

describe.each(PAGES)('scrolling $name', ({ path }) => {
  it('stays put once the hovered row is far out of view', async () => {
    await open(path);
    fireEvent.mouseMove(row(5));

    await scrollToRow(45);

    expect(scrollTop).toBe(45 * ROW);
    expect(inView(46)).toBe(true);
  });

  it('stays put once the row focused by the keyboard is far out of view', async () => {
    await open(path);
    fireEvent.keyDown(document.body, { key: 'j' });
    fireEvent.keyDown(document.body, { key: 'j' });

    await scrollToRow(45);

    expect(scrollTop).toBe(45 * ROW);
  });

  it.each([
    { key: 'j', lands: 6 },
    { key: 'k', lands: 4 },
  ])(
    'brings the row $key moves to into view from far away',
    async ({ key, lands }) => {
      await open(path);
      fireEvent.mouseMove(row(5));
      await scrollToRow(45);

      fireEvent.keyDown(document.body, { key });
      await settle();

      expect(inView(lands)).toBe(true);
    }
  );

  it('follows j past the bottom of the viewport', async () => {
    await open(path);

    for (let press = 0; press < 30; press += 1)
      fireEvent.keyDown(document.body, { key: 'j' });
    await settle();

    expect(inView(30)).toBe(true);
  });
});
