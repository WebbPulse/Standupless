/**
 * The cross-team "my issues" page. Covers that the read is fixed to the
 * caller with `assignee_id=me` and spans teams, that Assigned groups by
 * Focus by default and alone offers it, that rows group by status and name
 * their team, that the assignee filter is left out because the page
 * fixes it, that the display options hide sub-issues and completed issues,
 * that the Created and Subscribed tabs read by creator and subscriber, that the
 * Activity tab lists each issue the caller touched once, in the order of their
 * latest action, as the same keyboard list with that action beside each row,
 * that the number keys switch tabs, and the empty and failed states.
 */

import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { waitForListEndTrigger } from '@webbpulse/api-client/testing';
import { useState } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../api/issues';
import ShortcutProvider from '../../components/shortcuts/ShortcutProvider';
import { PeekProvider } from '../../components/workspace/PeekPane';
import type { WorkspaceContextType } from '../../contexts/WorkspaceContextDefinition';
import {
  CreateIssueContext,
  type CreateIssueState,
} from '../../hooks/useCreateIssue';
import type { MemberActivity } from '../../hooks/useMemberActivity';
import type {
  IssueListRead,
  MemberActivityListRead,
  MemberActivityRead,
  StatusRead,
  TeamRead,
  WorkspaceRead,
} from '../../types/Api';
import MyIssues, { ACTIVITY_EMPTY } from './MyIssues';
import {
  installFakeIntersectionObserver,
  reachListEnd,
} from '../../test/intersection';
import { teamConfigsFrom } from '../../test/teamConfigs';

const listMemberIssues =
  vi.fn<(userId: string) => Promise<MemberActivityListRead>>();

vi.mock('../../api/members', () => ({
  getMemberProfile: vi.fn(),
  listMemberActivity: vi.fn(),
  listMemberIssues: (_w: string, userId: string) => listMemberIssues(userId),
}));

/** Stands in for the feed of touched issues in the one test that sets it. */
const touchedFeed = vi.hoisted<{ hook: (() => MemberActivity) | null }>(() => ({
  hook: null,
}));

vi.mock('../../hooks/useMemberActivity', async (importOriginal) => {
  const original =
    await importOriginal<typeof import('../../hooks/useMemberActivity')>();
  return {
    ...original,
    useTouchedIssues: (workspaceId: string, userId: string): MemberActivity =>
      (touchedFeed.hook ?? original.useTouchedIssues)(workspaceId, userId),
  };
});

const listIssues =
  vi.fn<(query: Record<string, unknown>) => Promise<IssueListRead>>();
const listTeams = vi.fn<() => Promise<TeamRead[]>>();
const listStatuses = vi.fn<(teamId: string) => Promise<StatusRead[]>>();

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({
    isAuthenticated: true,
    user: { id: 'user-1', email: 'me@example.com' },
    isLoading: false,
    isBusy: false,
    login: vi.fn(),
    logout: vi.fn(),
    checkAuthStatus: vi.fn(),
  }),
}));

vi.mock('../../api/issues', async () => {
  const actual =
    await vi.importActual<typeof import('../../api/issues')>(
      '../../api/issues'
    );
  return {
    ...actual,
    listIssues: (_w: string, query: Record<string, unknown>) =>
      listIssues(query),
  };
});

vi.mock('../../api/teams', () => ({
  listTeamConfigs: () =>
    teamConfigsFrom(['team-1', 'team-2'], {
      statuses: listStatuses,
    }),
  listTeams: () => listTeams(),
  listStatuses: (_w: string, teamId: string) => listStatuses(teamId),
  listLabels: () => Promise.resolve([]),
  listTeamMembers: () => Promise.resolve([]),
  createLabel: vi.fn(),
}));

vi.mock('../../api/planning', () => ({
  listProjects: () => Promise.resolve({ projects: [], next_cursor: null }),
  listCycles: () => Promise.resolve({ cycles: [], next_cursor: null }),
}));

vi.mock('../../api/views', async () => {
  const actual =
    await vi.importActual<typeof import('../../api/views')>('../../api/views');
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

const useWorkspaceMock = vi.fn<() => WorkspaceContextType>();

vi.mock('../../hooks/useWorkspace', () => ({
  useWorkspace: () => useWorkspaceMock(),
}));

/** A team with the given name and prefix. */
const teamOf = (id: string, name: string, prefix: string): TeamRead => ({
  id,
  workspace_id: 'ws-1',
  name,
  key_prefix: prefix,
  description: null,
  estimate_scale: 'off',
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
  role: 'member',
});

const teams = [
  teamOf('team-1', 'Engine', 'ENG'),
  teamOf('team-2', 'Web', 'WEB'),
];

/** The same statuses in each team, told apart by id. */
const statusesFor = (teamId: string): StatusRead[] => [
  { id: `${teamId}-todo`, name: 'Todo', category: 'unstarted', position: 0 },
  { id: `${teamId}-done`, name: 'Done', category: 'completed', position: 1 },
];

/** An issue assigned to the caller with the given fields. */
const issue = (fields: Partial<OrderedIssueRead>): OrderedIssueRead => ({
  id: 'iss-1',
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: 'ENG-1',
  number: 1,
  title: 'Cache the token',
  body: null,
  status_id: 'team-1-todo',
  priority: 'high',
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
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
  ...fields,
});

const issues = [
  issue({}),
  issue({
    id: 'iss-2',
    team_id: 'team-2',
    key: 'WEB-4',
    number: 4,
    title: 'Ship the pricing page',
    status_id: 'team-2-todo',
  }),
  issue({
    id: 'iss-3',
    key: 'ENG-3',
    number: 3,
    title: 'Retire the old cache',
    status_id: 'team-1-done',
  }),
  issue({
    id: 'iss-4',
    key: 'ENG-5',
    number: 5,
    title: 'Measure hit rate',
    parent_id: 'iss-1',
  }),
];

/** A resolved workspace context, since the shell renders only once it is. */
const resolved = (): WorkspaceContextType => {
  const workspace: WorkspaceRead = {
    id: 'ws-1',
    name: 'Mine',
    slug: 'mine',
    plan: 'free',
    created_at: '2026-09-17T00:00:00Z',
    role: 'member',
  };
  return {
    workspace,
    isLoading: false,
    notFound: false,
    error: null,
    refresh: vi.fn(() => Promise.resolve()),
  };
};

const creator: CreateIssueState = {
  open: vi.fn(),
  close: vi.fn(),
  isOpen: false,
  canCreate: true,
  request: null,
};

/** Mounts the page at its route inside the shell's providers. */
const renderPage = (path = '/w/mine/issues') =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <ShortcutProvider>
        <PeekProvider>
          <CreateIssueContext.Provider value={creator}>
            <Routes>
              <Route path="/w/:slug/issues" element={<MyIssues />} />
            </Routes>
          </CreateIssueContext.Provider>
        </PeekProvider>
      </ShortcutProvider>
    </MemoryRouter>
  );

/** A status change the caller made on an issue. */
const statusChange = (
  id: string,
  createdAt: string,
  fields: Partial<MemberActivityRead>,
  from: string,
  to: string
): MemberActivityRead => ({
  type: 'issue_change',
  id,
  created_at: createdAt,
  issue_id: 'iss-1',
  issue_key: 'ENG-1',
  issue_title: 'Cache the token',
  team_id: 'team-1',
  comment: null,
  ...fields,
  activity: {
    activity_id: id,
    issue_id: fields.issue_id ?? 'iss-1',
    actor_id: 'user-1',
    actor_kind: 'user',
    kind: 'field_changed',
    field: 'status_id',
    from,
    to,
    created_at: createdAt,
  },
});

const myActivity: MemberActivityListRead = {
  activity: [
    {
      type: 'comment',
      id: 'c-1',
      created_at: '2026-10-21T10:00:00Z',
      issue_id: 'iss-2',
      issue_key: 'WEB-4',
      issue_title: 'Ship the pricing page',
      team_id: 'team-2',
      activity: null,
      comment: {
        comment_id: 'c-1',
        body: 'Pricing copy is ready',
        parent_comment_id: null,
      },
    },
    statusChange(
      'a-3',
      '2026-10-20T10:00:00Z',
      {},
      'team-1-todo',
      'team-1-done'
    ),
  ],
  next_cursor: null,
};

/** The issues a list read names by id, or every issue when it names none. */
const issuesFor = (query: Record<string, unknown>): OrderedIssueRead[] => {
  const named = query['issue_id'];
  if (named === undefined) return issues;
  const ids = new Set(Array.isArray(named) ? named : [named]);
  return issues.filter((row) => ids.has(row.id));
};

/** The ids of the list's rows, top to bottom. */
const rowIds = (): string[] =>
  Array.from(document.querySelectorAll('[data-row-id]')).map(
    (node) => node.getAttribute('data-row-id') ?? ''
  );

/** Lets every read and redraw that is still to come happen. */
const settle = async (): Promise<void> => {
  await act(async () => {
    await new Promise((done) => setTimeout(done, 50));
  });
};

afterEach(() => {
  touchedFeed.hook = null;
  vi.unstubAllGlobals();
});

beforeEach(() => {
  listMemberIssues.mockReset();
  listMemberIssues.mockResolvedValue(myActivity);
  listIssues.mockReset();
  listTeams.mockReset();
  listStatuses.mockReset();
  useWorkspaceMock.mockReset();
  useWorkspaceMock.mockReturnValue(resolved());
  listTeams.mockResolvedValue(teams);
  listStatuses.mockImplementation((teamId) =>
    Promise.resolve(statusesFor(teamId))
  );
  listIssues.mockImplementation((query) =>
    Promise.resolve({ issues: issuesFor(query), next_cursor: null })
  );
});

describe('my issues', () => {
  it('reads only what is assigned to the caller, across every team', async () => {
    renderPage();

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalledWith(
        expect.objectContaining({ assignee_id: 'me' })
      );
    });
    const [query] = listIssues.mock.calls[0] ?? [];
    expect(query).not.toHaveProperty('team_id');
  });

  it('groups Assigned by focus by default, hiding the empty sections', async () => {
    renderPage();

    const active = await screen.findByRole('list', {
      name: 'Other active work',
    });
    expect(within(active).getByText('Cache the token')).toBeInTheDocument();
    expect(
      within(active).getByText('Ship the pricing page')
    ).toBeInTheDocument();
    expect(
      within(screen.getByRole('list', { name: 'Completed' })).getByText(
        'Retire the old cache'
      )
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('list', { name: 'Urgent' })
    ).not.toBeInTheDocument();
  });

  it('offers Focus on Assigned and not on Created', async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText('Cache the token');
    await user.click(screen.getByRole('button', { name: 'Display' }));
    const grouping = await screen.findByLabelText('Grouping');
    expect(grouping).toHaveValue('focus');
    expect(
      within(grouping).getByRole('option', { name: 'Focus' })
    ).toBeInTheDocument();
    expect(
      within(screen.getByLabelText('Sub-grouping')).queryByRole('option', {
        name: 'Focus',
      })
    ).not.toBeInTheDocument();
  });

  it('keeps Created on status grouping and ignores a focus link there', async () => {
    const user = userEvent.setup();
    renderPage('/w/mine/issues?tab=created&group=focus');

    await screen.findByRole('list', { name: 'Todo' });
    await user.click(screen.getByRole('button', { name: 'Display' }));
    const grouping = await screen.findByLabelText('Grouping');
    expect(grouping).toHaveValue('status');
    expect(
      within(grouping).queryByRole('option', { name: 'Focus' })
    ).not.toBeInTheDocument();
  });

  it('groups the rows by status across teams and names each team', async () => {
    renderPage('/w/mine/issues?group=status');

    const todo = await screen.findByRole('list', { name: 'Todo' });
    expect(within(todo).getByText('Cache the token')).toBeInTheDocument();
    expect(within(todo).getByText('Ship the pricing page')).toBeInTheDocument();
    expect(within(todo).getAllByText('Web').length).toBeGreaterThan(0);
    expect(
      within(screen.getByRole('list', { name: 'Done' })).getByText(
        'Retire the old cache'
      )
    ).toBeInTheDocument();
  });

  it('links each row at the workspace key route', async () => {
    renderPage();

    expect(
      await screen.findByRole('link', { name: 'Ship the pricing page' })
    ).toHaveAttribute('href', '/w/mine/issues/WEB-4');
  });

  it('leaves the assignee out of the filter menu, since the page fixes it', async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText('Cache the token');
    await user.click(screen.getByRole('button', { name: 'Filter' }));

    expect(
      await screen.findByRole('option', { name: 'Priority' })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('option', { name: 'Assignee' })
    ).not.toBeInTheDocument();
  });

  it('hides sub-issues and completed issues from the display options', async () => {
    renderPage('/w/mine/issues?subs=0&done=0');

    expect(await screen.findByText('Cache the token')).toBeInTheDocument();
    expect(screen.queryByText('Measure hit rate')).not.toBeInTheDocument();
    expect(screen.queryByText('Retire the old cache')).not.toBeInTheDocument();
  });

  it('says so when nothing is assigned', async () => {
    listIssues.mockResolvedValue({ issues: [], next_cursor: null });
    renderPage();

    expect(
      await screen.findByText('Nothing is assigned to you right now.')
    ).toBeInTheDocument();
  });

  it('surfaces a failed read', async () => {
    listIssues.mockRejectedValue(new Error('boom'));
    renderPage();

    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });
  it('reads what the caller created on the Created tab', async () => {
    renderPage('/w/mine/issues?tab=created');

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalledWith(
        expect.objectContaining({ creator_id: 'me' })
      );
    });
    const [query] = listIssues.mock.calls[0] ?? [];
    expect(query).not.toHaveProperty('assignee_id');
    expect(
      await screen.findByRole('link', { name: 'Created' })
    ).toHaveAttribute('aria-current', 'page');
  });

  it('reads what the caller follows on the Subscribed tab', async () => {
    renderPage('/w/mine/issues?tab=subscribed');

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalledWith(
        expect.objectContaining({ subscriber_id: 'me' })
      );
    });
  });

  it('switches tabs from the toolbar', async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText('Cache the token');
    expect(screen.getByRole('link', { name: 'Assigned' })).toHaveAttribute(
      'aria-current',
      'page'
    );
    await user.click(screen.getByRole('link', { name: 'Subscribed' }));

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalledWith(
        expect.objectContaining({ subscriber_id: 'me' })
      );
    });
  });

  it('offers the assignee filter where the tab does not fix it', async () => {
    const user = userEvent.setup();
    renderPage('/w/mine/issues?tab=created');

    await screen.findByText('Cache the token');
    await user.click(screen.getByRole('button', { name: 'Filter' }));

    expect(
      await screen.findByRole('option', { name: 'Assignee' })
    ).toBeInTheDocument();
  });

  it('treats an unknown tab as Assigned', async () => {
    renderPage('/w/mine/issues?tab=nope');

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalledWith(
        expect.objectContaining({ assignee_id: 'me' })
      );
    });
  });

  it('lists the issues the caller acted on in the order of their latest action', async () => {
    renderPage('/w/mine/issues?tab=activity');

    await waitFor(() => {
      expect(rowIds()).toEqual(['iss-2', 'iss-1']);
    });
    expect(listMemberIssues).toHaveBeenCalledWith('me');
    expect(listIssues).toHaveBeenCalledWith(
      expect.objectContaining({ issue_id: ['iss-2', 'iss-1'] })
    );
    expect(screen.getByRole('link', { name: 'Activity' })).toHaveAttribute(
      'aria-current',
      'page'
    );
  });

  it("names the caller's latest action beside each row", async () => {
    renderPage('/w/mine/issues?tab=activity');

    await waitFor(() => {
      expect(rowIds()).toHaveLength(2);
    });
    const [first, second] = Array.from(
      document.querySelectorAll('[data-row-id]')
    );
    expect(first?.querySelector('[data-slot="note"]')).toHaveTextContent(
      'You commented'
    );
    expect(second?.querySelector('[data-slot="note"]')).toHaveTextContent(
      'You changed the status'
    );
  });

  it('moves and selects through the rows with j, k and x', async () => {
    renderPage('/w/mine/issues?tab=activity');

    await waitFor(() => {
      expect(rowIds()).toEqual(['iss-2', 'iss-1']);
    });
    const press = (key: string) => {
      fireEvent.keyDown(document.body, { key });
    };
    press('j');
    press('x');
    await waitFor(() => {
      expect(
        screen.getByRole('checkbox', { name: 'Select WEB-4' })
      ).toBeChecked();
    });
    press('j');
    press('x');
    await waitFor(() => {
      expect(
        screen.getByRole('checkbox', { name: 'Select ENG-1' })
      ).toBeChecked();
    });
    expect(
      screen.getByRole('toolbar', { name: 'Selected issues' })
    ).toBeInTheDocument();
    press('k');
    press('x');
    await waitFor(() => {
      expect(
        screen.getByRole('checkbox', { name: 'Select WEB-4' })
      ).not.toBeChecked();
    });
  });

  it('reads the next activity page only once the pager is on screen', async () => {
    installFakeIntersectionObserver();
    listMemberIssues
      .mockResolvedValueOnce({ ...myActivity, next_cursor: 'cur-2' })
      .mockResolvedValueOnce({ activity: [], next_cursor: null });
    renderPage('/w/mine/issues?tab=activity');

    await waitFor(() => {
      expect(rowIds()).toHaveLength(2);
    });
    await waitForListEndTrigger();
    expect(listMemberIssues).toHaveBeenCalledTimes(1);
    await reachListEnd();
    await waitFor(() => {
      expect(listMemberIssues).toHaveBeenCalledTimes(2);
    });
  });

  it('reads every activity page while the pager stays on screen', async () => {
    installFakeIntersectionObserver();
    const [first, second] = myActivity.activity;
    if (first === undefined || second === undefined)
      throw new Error('The activity fixture needs two rows.');
    listMemberIssues
      .mockResolvedValueOnce({ activity: [first], next_cursor: 'cur-2' })
      .mockResolvedValueOnce({ activity: [second], next_cursor: 'cur-3' })
      .mockResolvedValueOnce({ activity: [], next_cursor: null });
    renderPage('/w/mine/issues?tab=activity');

    await waitFor(() => {
      expect(rowIds()).toHaveLength(1);
    });
    await reachListEnd();
    await waitFor(() => {
      expect(listMemberIssues).toHaveBeenCalledTimes(3);
    });
    await settle();
    expect(listMemberIssues).toHaveBeenCalledTimes(3);
    expect(rowIds()).toHaveLength(2);
  });

  it('reads on when an activity page lands before its wait is drawn', async () => {
    installFakeIntersectionObserver();
    const onRead = vi.fn();
    /** Three pages, the last one empty, whose reads start and end in one draw. */
    const useQuickFeed = (): MemberActivity => {
      const [pages, setPages] = useState(1);
      const [isPaging, setIsPaging] = useState(false);
      return {
        activity: myActivity.activity.slice(0, pages),
        isLoading: false,
        error: null,
        isPaging,
        hasMore: pages < 3,
        loadMore: () => {
          onRead();
          setIsPaging(true);
          setPages((loaded) => loaded + 1);
          setIsPaging(false);
        },
        pageError: null,
      };
    };
    touchedFeed.hook = useQuickFeed;
    renderPage('/w/mine/issues?tab=activity');

    await waitFor(() => {
      expect(rowIds()).toHaveLength(1);
    });
    await reachListEnd();
    await settle();
    expect(onRead).toHaveBeenCalledTimes(2);
    expect(rowIds()).toHaveLength(2);
  });

  it('does not ask again by itself after a later activity page fails', async () => {
    installFakeIntersectionObserver();
    listMemberIssues
      .mockResolvedValueOnce({ ...myActivity, next_cursor: 'cur-2' })
      .mockRejectedValue(new Error('Offline'));
    renderPage('/w/mine/issues?tab=activity');

    await waitFor(() => {
      expect(rowIds()).toHaveLength(2);
    });
    await reachListEnd();
    await settle();
    expect(listMemberIssues).toHaveBeenCalledTimes(2);

    fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
    await settle();
    expect(listMemberIssues).toHaveBeenCalledTimes(3);
  });

  it('says so when the caller has no activity yet', async () => {
    listMemberIssues.mockResolvedValue({ activity: [], next_cursor: null });
    renderPage('/w/mine/issues?tab=activity');

    expect(await screen.findByText(ACTIVITY_EMPTY)).toBeInTheDocument();
    expect(listIssues).not.toHaveBeenCalled();
  });

  it('surfaces a failed activity read', async () => {
    listMemberIssues.mockRejectedValue(new Error('boom'));
    renderPage('/w/mine/issues?tab=activity');

    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });

  it('does not read activity on the issue tabs', async () => {
    renderPage();

    await screen.findByText('Cache the token');
    expect(listMemberIssues).not.toHaveBeenCalled();
  });

  it('switches to the Activity tab with 4 and back to Assigned with 1', async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText('Cache the token');
    await user.keyboard('4');

    await waitFor(() => {
      expect(screen.getByRole('link', { name: 'Activity' })).toHaveAttribute(
        'aria-current',
        'page'
      );
    });
    await waitFor(() => {
      expect(listMemberIssues).toHaveBeenCalledWith('me');
    });

    await user.keyboard('1');
    await waitFor(() => {
      expect(screen.getByRole('link', { name: 'Assigned' })).toHaveAttribute(
        'aria-current',
        'page'
      );
    });
  });
});
