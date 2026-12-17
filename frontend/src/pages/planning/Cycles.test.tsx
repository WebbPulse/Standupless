/**
 * The cycles page. Covers that the list is read under the team the route
 * names, that the running cycle leads the page while the rest group into
 * upcoming and past, that creating sends no status because the server derives
 * it, that the controls a role may not use are not drawn, and that velocity
 * and capacity guidance read under the current cycle, with the velocity chart
 * at a fixed height and small text whatever the width. A parent team's list
 * rolls up its sub-teams' cycles on the same dates until the toggle narrows
 * it to the team alone. J and K move a highlight through the current cycle
 * and the open groups' rows, skipping a folded group, and Enter opens the
 * highlighted cycle. The header menu opens the cycle calendar dialog, which
 * shows the feed URL only once it is minted and can make a new one or turn
 * the feed off. A cycle's menu edits its name, goal and dates in a dialog
 * that shows the server's refusal inline and offers Undo once saved, and the
 * current cycle's menu ends it today behind a confirm that it cannot be
 * undone. Days with no cycle read as a "Cycles paused" row, and an upcoming
 * row carries a capacity dial against the recent velocity. An empty team
 * offers Create cycle to a writer and the message alone to a guest, and a
 * team with cycles turned off links an admin to its cycle settings. The
 * timeline band draws every cycle as a bar that opens it, folded past ones
 * included, remembers its zoom, rings the cycle the J and K highlight rests
 * on, and moves focus between bars with the arrow, Home and End keys.
 */

import { ApiError } from '@webbpulse/api-client';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { WorkspaceContextType } from '../../contexts/WorkspaceContextDefinition';
import type {
  CycleCalendarFeedRead,
  CycleCreate,
  CycleListRead,
  CycleRead,
  CycleSettingsRead,
  CycleStartTodayRead,
  TeamRead,
  VelocityRead,
  WorkspaceRead,
  WorkspaceRole,
} from '../../types/Api';
import { clearToasts, currentToasts } from '../../lib/toast';
import Cycles from './Cycles';

const listCycles = vi.fn<(query: unknown) => Promise<CycleListRead>>();
const createCycle = vi.fn<(body: CycleCreate) => Promise<CycleRead>>();
const updateCycle = vi.fn<(id: string, body: unknown) => Promise<CycleRead>>();
const deleteCycle = vi.fn<(id: string) => Promise<void>>();
const startCycleToday =
  vi.fn<(id: string, teamId: string) => Promise<CycleStartTodayRead>>();
const endCycleToday =
  vi.fn<(id: string, teamId: string) => Promise<CycleRead>>();
const listTeams = vi.fn<() => Promise<TeamRead[]>>();
const getVelocity = vi.fn<(teamId: string) => Promise<VelocityRead>>();
const getCycleCalendarFeed =
  vi.fn<(teamId: string) => Promise<CycleCalendarFeedRead>>();
const createCycleCalendarFeed =
  vi.fn<(teamId: string) => Promise<CycleCalendarFeedRead>>();
const revokeCycleCalendarFeed = vi.fn<(teamId: string) => Promise<void>>();
const getCycleSettings =
  vi.fn<(teamId: string) => Promise<CycleSettingsRead>>();

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({
    isAuthenticated: true,
    user: null,
    isLoading: false,
    isBusy: false,
    login: vi.fn(),
    logout: vi.fn(),
    checkAuthStatus: vi.fn(),
  }),
}));

vi.mock('../../api/planning', () => ({
  listCycles: (_w: string, query: unknown) => listCycles(query),
  createCycle: (_w: string, body: CycleCreate) => createCycle(body),
  updateCycle: (_w: string, id: string, body: unknown) => updateCycle(id, body),
  deleteCycle: (_w: string, id: string) => deleteCycle(id),
  startCycleToday: (_w: string, id: string, teamId: string) =>
    startCycleToday(id, teamId),
  endCycleToday: (_w: string, id: string, teamId: string) =>
    endCycleToday(id, teamId),
  getVelocity: (_w: string, teamId: string) => getVelocity(teamId),
  getCycleCalendarFeed: (_w: string, teamId: string) =>
    getCycleCalendarFeed(teamId),
  createCycleCalendarFeed: (_w: string, teamId: string) =>
    createCycleCalendarFeed(teamId),
  revokeCycleCalendarFeed: (_w: string, teamId: string) =>
    revokeCycleCalendarFeed(teamId),
}));

/** Two closed cycles and the running one to plan against. */
const velocity: VelocityRead = {
  team_id: 'proj-1',
  estimate_scale: 'off',
  cycles: [
    {
      cycle_id: 'old-1',
      name: 'Sprint A',
      start_date: '2026-08-01',
      end_date: '2026-08-14',
      completed_issues: 4,
      completed_points: 8,
      scope_issues: 6,
      scope_points: 12,
      carried_out: 2,
      carried_out_points: 4,
    },
    {
      cycle_id: 'old-2',
      name: 'Sprint B',
      start_date: '2026-08-15',
      end_date: '2026-08-28',
      completed_issues: 6,
      completed_points: 12,
      scope_issues: 6,
      scope_points: 12,
      carried_out: 0,
      carried_out_points: 0,
    },
  ],
  average_points: 10,
  average_issues: 5,
  upcoming: {
    cycle_id: 'cyc-1',
    name: 'Sprint 1',
    status: 'active',
    start_date: '2026-09-01',
    end_date: '2026-09-14',
    scope_issues: 7,
    scope_points: 9,
    carried_in: 2,
    carried_in_points: 4,
  },
};

vi.mock('../../api/teams', () => ({
  listTeams: () => listTeams(),
  getCycleSettings: (_w: string, teamId: string) => getCycleSettings(teamId),
}));

/** A team's cycle settings, on or off. */
const cycleSettings = (enabled: boolean): CycleSettingsRead => ({
  team_id: 'proj-1',
  enabled,
  duration_weeks: 2,
  cooldown_weeks: 0,
  start_weekday: 0,
  upcoming_count: 2,
  auto_add_started: false,
  auto_add_completed: false,
  move_unfinished: true,
  updated_at: null,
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

const team: TeamRead = {
  id: 'proj-1',
  workspace_id: 'ws-1',
  name: 'Engine',
  key_prefix: 'ENG',
  description: null,
  estimate_scale: 'off',
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
  role: 'member',
};

const cycle: CycleRead = {
  cycle_id: 'cyc-1',
  workspace_id: 'ws-1',
  team_id: 'proj-1',
  name: 'Sprint 1',
  start_date: '2026-09-01',
  end_date: '2026-09-14',
  goal: 'Ship the engine',
  cancelled: false,
  status: 'active',
  counts: { todo: 1, in_progress: 1, done: 2, cancelled: 0, total: 4 },
  created_by: 'user-1',
  created_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
};

/** A cycle that has not started, which is the shape the dense rows draw. */
const upcoming: CycleRead = {
  ...cycle,
  cycle_id: 'cyc-2',
  name: 'Sprint 2',
  start_date: '2026-09-15',
  end_date: '2026-09-28',
  status: 'upcoming',
};

const resolved = (role: WorkspaceRole): WorkspaceContextType => {
  const workspace: WorkspaceRead = {
    id: 'ws-1',
    name: 'Mine',
    slug: 'mine',
    plan: 'free',
    created_at: '2026-09-17T00:00:00Z',
    role,
  };
  return {
    workspace,
    isLoading: false,
    notFound: false,
    error: null,
    refresh: vi.fn(() => Promise.resolve()),
  };
};

const renderPage = (entry = '/w/mine/team/ENG/cycles') =>
  render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/w/:slug/team/:keyPrefix/cycles" element={<Cycles />} />
      </Routes>
    </MemoryRouter>
  );

/** Opens one cycle's `...` menu and picks an action from it. */
const pickAction = async (title: string, action: string) => {
  await userEvent.click(
    await screen.findByRole('button', { name: `${title} actions` })
  );
  await userEvent.click(screen.getByRole('menuitem', { name: action }));
};

/** Opens the create dialog, which the page no longer keeps open on the page. */
const openCreate = async () => {
  await userEvent.click(screen.getByRole('button', { name: 'New cycle' }));
  return screen.findByRole('dialog');
};

beforeEach(() => {
  listCycles.mockReset();
  createCycle.mockReset();
  updateCycle.mockReset();
  deleteCycle.mockReset();
  listTeams.mockReset();
  useWorkspaceMock.mockReset();
  useWorkspaceMock.mockReturnValue(resolved('member'));
  listTeams.mockResolvedValue([team]);
  listCycles.mockResolvedValue({ cycles: [cycle], next_cursor: null });
  getCycleSettings.mockReset();
  getCycleSettings.mockResolvedValue(cycleSettings(true));
  createCycle.mockResolvedValue(cycle);
  updateCycle.mockResolvedValue(cycle);
  deleteCycle.mockResolvedValue(undefined);
  startCycleToday.mockReset();
  startCycleToday.mockResolvedValue({
    cycle: { ...upcoming, status: 'active' },
    ended: { ...cycle, status: 'completed' },
    moved_issues: 2,
  });
  endCycleToday.mockReset();
  endCycleToday.mockResolvedValue({ ...cycle, end_date: '2026-09-10' });
  clearToasts();
  getVelocity.mockReset();
  getVelocity.mockResolvedValue(velocity);
  getCycleCalendarFeed.mockReset();
  getCycleCalendarFeed.mockResolvedValue({ team_id: 'proj-1', active: false });
  createCycleCalendarFeed.mockReset();
  createCycleCalendarFeed.mockResolvedValue({
    team_id: 'proj-1',
    active: true,
    created_at: '2026-10-25T00:00:00Z',
    url: 'https://api.example.test/api/workspaces/ws-1/teams/proj-1/cycles.ics?token=user-1.secret',
  });
  revokeCycleCalendarFeed.mockReset();
  revokeCycleCalendarFeed.mockResolvedValue(undefined);
});

describe('velocity', () => {
  it('charts the closed cycles with their average', async () => {
    renderPage();

    const panel = await screen.findByRole('region', { name: 'Velocity' });
    expect(getVelocity).toHaveBeenCalledWith('proj-1');
    expect(
      within(panel).getByText('Average 5 issues over the last 2 cycles')
    ).toBeInTheDocument();
    expect(within(panel).getAllByTestId('velocity-bar')).toHaveLength(2);
  });

  it('draws the velocity chart at a fixed height with small text', async () => {
    renderPage();

    const panel = await screen.findByRole('region', { name: 'Velocity' });
    const svg = within(panel).getByTestId('velocity-svg');
    expect(svg).toHaveAttribute('height', '160');
    for (const label of Array.from(svg.querySelectorAll('text'))) {
      expect(label).toHaveAttribute('font-size', '11');
    }
  });

  it('guides capacity against the average and counts the carry-over', async () => {
    renderPage();

    const guidance = await screen.findByTestId('capacity-guidance');
    expect(guidance).toHaveTextContent(
      'Sprint 1 has 7 issues planned against an average of 5. That is 2 over what the team usually completes.'
    );
    expect(guidance).toHaveTextContent(
      '2 issues of that rolled over from the previous cycle.'
    );
  });

  it('reads in points for a team that estimates, with a switch back to issues', async () => {
    const user = userEvent.setup();
    getVelocity.mockResolvedValue({ ...velocity, estimate_scale: 'fibonacci' });
    renderPage();

    const guidance = await screen.findByTestId('capacity-guidance');
    expect(guidance).toHaveTextContent(
      'Sprint 1 has 9 points planned against an average of 10. There is room for about 1 more.'
    );

    await user.click(screen.getByRole('button', { name: 'Issues' }));

    expect(screen.getByTestId('capacity-guidance')).toHaveTextContent(
      '7 issues planned'
    );
  });

  it('waits for a closed cycle before charting', async () => {
    getVelocity.mockResolvedValue({ ...velocity, cycles: [], upcoming: null });
    renderPage();

    expect(
      await screen.findByText('Velocity shows once a cycle has closed.')
    ).toBeInTheDocument();
    expect(screen.queryByTestId('capacity-guidance')).toBeNull();
  });
});

describe('reading the list', () => {
  it('reads under the team the route names', async () => {
    renderPage();

    await waitFor(() => {
      expect(listCycles).toHaveBeenCalledWith({
        team_id: 'proj-1',
        order: 'desc',
        limit: 100,
      });
    });
  });

  it('paints the newest page after one read and loads older cycles on demand', async () => {
    const user = userEvent.setup();
    const older: CycleRead = {
      ...cycle,
      cycle_id: 'cyc-old',
      name: 'Old sprint',
      number: 0,
      status: 'completed',
      start_date: '2026-08-01',
      end_date: '2026-08-14',
    };
    listCycles.mockImplementation((query) =>
      Promise.resolve(
        (query as { cursor?: string }).cursor === 'older'
          ? { cycles: [older], next_cursor: null }
          : { cycles: [cycle], next_cursor: 'older' }
      )
    );
    renderPage();

    await screen.findByRole('region', { name: 'Current cycle' });
    expect(listCycles).toHaveBeenCalledTimes(1);
    expect(screen.queryAllByText('Old sprint')).toHaveLength(0);

    await user.click(
      await screen.findByRole('button', { name: 'Load older cycles' })
    );
    await user.click(await screen.findByRole('button', { name: /Past/ }));

    expect((await screen.findAllByText('Old sprint')).length).toBeGreaterThan(
      0
    );
    expect(listCycles).toHaveBeenLastCalledWith(
      expect.objectContaining({ cursor: 'older', order: 'desc' })
    );
    expect(
      screen.queryByRole('button', { name: 'Load older cycles' })
    ).toBeNull();
  });

  it('leads with the running cycle, in full rather than as a row', async () => {
    renderPage();

    const card = within(
      await screen.findByRole('region', { name: 'Current cycle' })
    );
    expect(card.getByText('Sprint 1')).toBeInTheDocument();
    expect(card.getByText('Current')).toBeInTheDocument();
    expect(card.getByRole('link', { name: 'Sprint 1' })).toHaveAttribute(
      'href',
      '/w/mine/team/ENG/cycles/cyc-1'
    );
    expect(card.getByText(/2026-09-01 to 2026-09-14/)).toBeInTheDocument();
    expect(card.getByText('Ship the engine')).toBeInTheDocument();
    expect(card.getByText(/4 issues/)).toBeInTheDocument();
  });

  it('draws a cycle that has not started as a row under Upcoming that opens it', async () => {
    listCycles.mockResolvedValue({
      cycles: [cycle, upcoming],
      next_cursor: null,
    });

    renderPage();

    const link = await screen.findByRole('link', { name: 'Sprint 2' });
    expect(link).toHaveAttribute('href', '/w/mine/team/ENG/cycles/cyc-2');
    const row = within(link.closest('li') as HTMLElement);
    expect(row.getByText(/2026-09-15 to 2026-09-28/)).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Upcoming/ })
    ).toBeInTheDocument();
  });

  it('keeps the past folded away until it is asked for', async () => {
    listCycles.mockResolvedValue({
      cycles: [{ ...upcoming, name: 'Sprint 0', status: 'completed' }],
      next_cursor: null,
    });

    renderPage();

    const group = await screen.findByRole('button', { name: /Past/ });
    expect(group).toHaveAttribute('aria-expanded', 'false');
    expect(
      screen.queryByRole('link', { name: 'Sprint 0' })
    ).not.toBeInTheDocument();

    await userEvent.click(group);

    expect(screen.getByRole('link', { name: 'Sprint 0' })).toBeInTheDocument();
  });

  it('offers the first cycle with its shortcut when the team has none', async () => {
    listCycles.mockResolvedValue({ cycles: [], next_cursor: null });

    renderPage();

    const empty = (await screen.findByText(/No cycles yet/)).closest('div');
    if (empty === null) throw new Error('no empty state');
    expect(within(empty).getByText('N')).toBeInTheDocument();
    await userEvent.click(
      within(empty).getByRole('button', { name: 'Create cycle' })
    );

    expect(await screen.findByRole('dialog')).toBeInTheDocument();
  });

  it('shows a guest the empty message alone', async () => {
    useWorkspaceMock.mockReturnValue(resolved('guest'));
    const { role: _role, ...roleless } = team;
    listTeams.mockResolvedValue([roleless]);
    listCycles.mockResolvedValue({ cycles: [], next_cursor: null });

    renderPage();

    const empty = (await screen.findByText(/No cycles yet/)).closest('div');
    if (empty === null) throw new Error('no empty state');
    expect(within(empty).queryByRole('button')).toBeNull();
  });

  it('links an admin to the cycle settings when cycles are turned off', async () => {
    useWorkspaceMock.mockReturnValue(resolved('admin'));
    listCycles.mockResolvedValue({ cycles: [], next_cursor: null });
    getCycleSettings.mockResolvedValue(cycleSettings(false));

    renderPage();

    expect(
      await screen.findByText('Cycles are turned off for this team.')
    ).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'Turn on cycles in team settings' })
    ).toHaveAttribute('href', '/w/mine/team/ENG/settings#team-settings-cycles');
  });

  it('shows a member that cycles are off without the settings link', async () => {
    listCycles.mockResolvedValue({ cycles: [], next_cursor: null });
    getCycleSettings.mockResolvedValue(cycleSettings(false));

    renderPage();

    expect(
      await screen.findByText('Cycles are turned off for this team.')
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('link', { name: 'Turn on cycles in team settings' })
    ).toBeNull();
  });

  it('shows the team is invisible rather than an empty list', async () => {
    listTeams.mockResolvedValue([]);

    renderPage();

    expect(
      await screen.findByText(
        'That team does not exist, or you are not a member of it.'
      )
    ).toBeInTheDocument();
  });
});

describe('writing', () => {
  it('creates without a status, which the server derives from the dates', async () => {
    renderPage();
    await screen.findByRole('link', { name: 'Sprint 1' });
    await openCreate();

    await userEvent.type(screen.getByLabelText('Name'), 'Sprint 2');
    await userEvent.type(screen.getByLabelText('Start date'), '2026-09-15');
    await userEvent.type(screen.getByLabelText('End date'), '2026-09-28');
    await userEvent.click(screen.getByRole('button', { name: 'Create cycle' }));

    await waitFor(() => {
      expect(createCycle).toHaveBeenCalled();
    });
    const body = createCycle.mock.calls[0]?.[0];
    expect(body).not.toHaveProperty('status');
    expect(body?.team_id).toBe('proj-1');
    expect(body?.name).toBe('Sprint 2');
  });

  it('refuses to create until both dates are set', async () => {
    renderPage();
    await screen.findByRole('link', { name: 'Sprint 1' });
    await openCreate();

    await userEvent.type(screen.getByLabelText('Name'), 'Sprint 2');

    expect(screen.getByRole('button', { name: 'Create cycle' })).toBeDisabled();
  });

  it('refuses an end date before the start date', async () => {
    renderPage();
    await screen.findByRole('link', { name: 'Sprint 1' });
    await openCreate();

    await userEvent.type(screen.getByLabelText('Name'), 'Sprint 2');
    await userEvent.type(screen.getByLabelText('Start date'), '2026-09-28');
    await userEvent.type(screen.getByLabelText('End date'), '2026-09-15');

    expect(
      await screen.findByText('The end date cannot fall before the start date.')
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create cycle' })).toBeDisabled();
  });

  it('cancels a cycle through the team that names the row', async () => {
    listCycles.mockResolvedValue({ cycles: [upcoming], next_cursor: null });

    renderPage();

    await pickAction('Sprint 2', 'Cancel cycle');

    await waitFor(() => {
      expect(updateCycle).toHaveBeenCalledWith('cyc-2', {
        team_id: 'proj-1',
        cancelled: true,
      });
    });
  });

  it('cancels the running cycle from its card', async () => {
    renderPage();

    const card = within(
      await screen.findByRole('region', { name: 'Current cycle' })
    );
    await userEvent.click(
      card.getByRole('button', { name: 'Sprint 1 actions' })
    );
    await userEvent.click(
      screen.getByRole('menuitem', { name: 'Cancel cycle' })
    );

    await waitFor(() => {
      expect(updateCycle).toHaveBeenCalledWith('cyc-1', {
        team_id: 'proj-1',
        cancelled: true,
      });
    });
  });

  it('offers to restore a cycle that was cancelled', async () => {
    listCycles.mockResolvedValue({
      cycles: [{ ...upcoming, cancelled: true, status: 'cancelled' }],
      next_cursor: null,
    });

    renderPage();

    await userEvent.click(await screen.findByRole('button', { name: /Past/ }));
    await pickAction('Sprint 2', 'Restore cycle');

    await waitFor(() => {
      expect(updateCycle).toHaveBeenCalledWith('cyc-2', {
        team_id: 'proj-1',
        cancelled: false,
      });
    });
  });

  it('deletes as an admin', async () => {
    useWorkspaceMock.mockReturnValue(resolved('admin'));
    listCycles.mockResolvedValue({ cycles: [upcoming], next_cursor: null });

    renderPage();

    await pickAction('Sprint 2', 'Delete cycle');

    await waitFor(() => {
      expect(deleteCycle).toHaveBeenCalledWith('cyc-2');
    });
  });

  it('starts the next upcoming cycle today after a confirm naming it and the count', async () => {
    const later: CycleRead = {
      ...upcoming,
      cycle_id: 'cyc-3',
      name: 'Sprint 3',
      start_date: '2026-09-29',
      end_date: '2026-10-12',
    };
    listCycles.mockResolvedValue({
      cycles: [cycle, upcoming, later],
      next_cursor: null,
    });

    renderPage();

    await pickAction('Sprint 2', 'Start cycle today');

    const dialog = within(await screen.findByRole('dialog'));
    expect(
      dialog.getByText(
        'Sprint 2 will start today and Sprint 1 will end yesterday. 2 open issues will move from Sprint 1 into Sprint 2.'
      )
    ).toBeInTheDocument();
    expect(startCycleToday).not.toHaveBeenCalled();

    await userEvent.click(
      dialog.getByRole('button', { name: 'Start Sprint 2' })
    );

    await waitFor(() => {
      expect(startCycleToday).toHaveBeenCalledWith('cyc-2', 'proj-1');
    });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });

  it('offers start today only on the next upcoming cycle', async () => {
    const later: CycleRead = {
      ...upcoming,
      cycle_id: 'cyc-3',
      name: 'Sprint 3',
      start_date: '2026-09-29',
      end_date: '2026-10-12',
    };
    listCycles.mockResolvedValue({
      cycles: [cycle, upcoming, later],
      next_cursor: null,
    });

    renderPage();

    await userEvent.click(
      await screen.findByRole('button', { name: 'Sprint 3 actions' })
    );
    expect(
      screen.queryByRole('menuitem', { name: 'Start cycle today' })
    ).not.toBeInTheDocument();
    await userEvent.keyboard('{Escape}');

    const card = within(screen.getByRole('region', { name: 'Current cycle' }));
    await userEvent.click(
      card.getByRole('button', { name: 'Sprint 1 actions' })
    );
    expect(
      screen.queryByRole('menuitem', { name: 'Start cycle today' })
    ).not.toBeInTheDocument();
  });

  it('keeps the confirm open with the reason when the server refuses', async () => {
    listCycles.mockResolvedValue({
      cycles: [cycle, upcoming],
      next_cursor: null,
    });
    startCycleToday.mockRejectedValue(
      new Error('Only the next upcoming cycle can start today')
    );

    renderPage();

    await pickAction('Sprint 2', 'Start cycle today');
    const dialog = within(await screen.findByRole('dialog'));
    await userEvent.click(
      dialog.getByRole('button', { name: 'Start Sprint 2' })
    );

    expect(await dialog.findByRole('alert')).toBeInTheDocument();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });
});

/** Opens the header menu and the cycle calendar dialog from it. */
const openCalendar = async () => {
  await userEvent.click(
    await screen.findByRole('button', { name: 'Cycles options' })
  );
  await userEvent.click(
    screen.getByRole('menuitem', { name: 'Subscribe to cycle calendar' })
  );
  return within(await screen.findByRole('dialog'));
};

describe('cycle calendar', () => {
  it('mints a feed URL for the team and copies it', async () => {
    const writeText = vi.fn<(text: string) => Promise<void>>(() =>
      Promise.resolve()
    );
    Object.defineProperty(globalThis.navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    });

    renderPage();
    const dialog = await openCalendar();

    expect(getCycleCalendarFeed).toHaveBeenCalledWith('proj-1');
    expect(dialog.getByText('How to subscribe')).toBeInTheDocument();
    expect(dialog.queryByLabelText('Calendar URL')).not.toBeInTheDocument();

    await userEvent.click(
      await dialog.findByRole('button', { name: 'Create calendar URL' })
    );

    expect(createCycleCalendarFeed).toHaveBeenCalledWith('proj-1');
    const url =
      'https://api.example.test/api/workspaces/ws-1/teams/proj-1/cycles.ics?token=user-1.secret';
    expect(await dialog.findByLabelText('Calendar URL')).toHaveValue(url);
    expect(
      dialog.getByRole('link', { name: 'Open in calendar app' })
    ).toHaveAttribute('href', url.replace('https:', 'webcal:'));

    await userEvent.click(dialog.getByRole('button', { name: 'Copy' }));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith(url);
    });
    expect(
      await dialog.findByRole('button', { name: 'Copied' })
    ).toBeInTheDocument();
  });

  it('offers a new URL or turning off an active feed without showing its URL', async () => {
    getCycleCalendarFeed.mockResolvedValue({
      team_id: 'proj-1',
      active: true,
      created_at: '2026-10-20T00:00:00Z',
    });

    renderPage();
    const dialog = await openCalendar();

    expect(
      await dialog.findByRole('button', { name: 'Make a new URL' })
    ).toBeInTheDocument();
    expect(dialog.queryByLabelText('Calendar URL')).not.toBeInTheDocument();

    await userEvent.click(
      dialog.getByRole('button', { name: 'Turn off feed' })
    );

    await waitFor(() => {
      expect(revokeCycleCalendarFeed).toHaveBeenCalledWith('proj-1');
    });
    expect(
      await dialog.findByRole('button', { name: 'Create calendar URL' })
    ).toBeInTheDocument();
    expect(
      dialog.queryByRole('button', { name: 'Turn off feed' })
    ).not.toBeInTheDocument();
  });

  it('is offered to a guest, who can read the cycles', async () => {
    useWorkspaceMock.mockReturnValue(resolved('guest'));

    renderPage();

    expect(
      await screen.findByRole('button', { name: 'Cycles options' })
    ).toBeInTheDocument();
  });
});

describe('what a role is offered', () => {
  it('draws no create or cancel control for a guest', async () => {
    useWorkspaceMock.mockReturnValue(resolved('guest'));
    const { role: _role, ...roleless } = team;
    listTeams.mockResolvedValue([roleless]);
    listCycles.mockResolvedValue({ cycles: [upcoming], next_cursor: null });

    renderPage();
    await screen.findByRole('link', { name: 'Sprint 2' });

    expect(
      screen.queryByRole('button', { name: 'New cycle' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Sprint 2 actions' })
    ).not.toBeInTheDocument();
  });

  it('draws no delete control for a plain member', async () => {
    listCycles.mockResolvedValue({ cycles: [upcoming], next_cursor: null });

    renderPage();

    await userEvent.click(
      await screen.findByRole('button', { name: 'Sprint 2 actions' })
    );
    expect(
      screen.getByRole('menuitem', { name: 'Cancel cycle' })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('menuitem', { name: 'Delete cycle' })
    ).not.toBeInTheDocument();
  });
});

describe('rolling up sub-teams', () => {
  /** A sub-team of the team above, on its parent's schedule. */
  const subTeam: TeamRead = {
    ...team,
    id: 'proj-2',
    name: 'Engine API',
    key_prefix: 'API',
    parent_team_id: 'proj-1',
  };

  /** The sub-team's cycle over the same days, with two more done issues. */
  const subCycle: CycleRead = {
    ...cycle,
    cycle_id: 'cyc-9',
    team_id: 'proj-2',
    name: 'API Sprint 1',
    counts: { todo: 0, in_progress: 0, done: 2, cancelled: 0, total: 2 },
  };

  beforeEach(() => {
    listTeams.mockResolvedValue([team, subTeam]);
    listCycles.mockResolvedValue({
      cycles: [cycle, subCycle],
      next_cursor: null,
    });
  });

  it('counts the sub-team issues in the matching cycle by default', async () => {
    renderPage();

    const card = within(
      await screen.findByRole('region', { name: 'Current cycle' })
    );
    expect(await card.findByText(/6 issues/)).toBeInTheDocument();
    expect(card.getByText('67%')).toBeInTheDocument();
    expect(listCycles).toHaveBeenCalledWith(
      expect.objectContaining({ team_id: 'proj-1', include_sub_teams: true })
    );
    expect(screen.queryByText('API Sprint 1')).toBeNull();
    expect(
      screen.getByRole('button', { name: 'Including sub-teams' })
    ).toHaveAttribute('aria-pressed', 'true');
  });

  it('narrows to the team alone from the toggle', async () => {
    const user = userEvent.setup();
    listCycles.mockImplementation((query) =>
      Promise.resolve({
        cycles:
          (query as { include_sub_teams?: boolean }).include_sub_teams === true
            ? [cycle, subCycle]
            : [cycle],
        next_cursor: null,
      })
    );
    renderPage();

    await user.click(
      await screen.findByRole('button', { name: 'Including sub-teams' })
    );

    const card = within(
      await screen.findByRole('region', { name: 'Current cycle' })
    );
    expect(await card.findByText(/4 issues/)).toBeInTheDocument();
    expect(listCycles).toHaveBeenLastCalledWith({
      team_id: 'proj-1',
      order: 'desc',
      limit: 100,
    });
    expect(
      screen.getByRole('button', { name: 'This team only' })
    ).toHaveAttribute('aria-pressed', 'false');
  });

  it('draws no toggle for a team without sub-teams', async () => {
    listTeams.mockResolvedValue([team]);
    listCycles.mockResolvedValue({ cycles: [cycle], next_cursor: null });
    renderPage();

    await screen.findByRole('region', { name: 'Current cycle' });
    expect(screen.queryByTestId('sub-team-roll-up')).toBeNull();
  });
});

/** Shows where Enter took the page. */
const Landed = () => <p data-testid="detail">{useLocation().pathname}</p>;

/** The page with a cycle route beside it, so opening a cycle can be seen. */
const renderNavigable = () =>
  render(
    <MemoryRouter initialEntries={['/w/mine/team/ENG/cycles']}>
      <Routes>
        <Route path="/w/:slug/team/:keyPrefix/cycles" element={<Cycles />} />
        <Route
          path="/w/:slug/team/:keyPrefix/cycles/:cycleId"
          element={<Landed />}
        />
      </Routes>
    </MemoryRouter>
  );

describe('keyboard', () => {
  const closed: CycleRead = {
    ...upcoming,
    cycle_id: 'cyc-0',
    name: 'Sprint 0',
    status: 'completed',
  };

  beforeEach(() => {
    listCycles.mockResolvedValue({
      cycles: [closed, cycle, upcoming],
      next_cursor: null,
    });
  });

  it('moves the highlight from the current cycle to the upcoming rows', async () => {
    const user = userEvent.setup();
    renderNavigable();
    const card = await screen.findByRole('region', { name: 'Current cycle' });

    await user.keyboard('j');
    expect(card).toHaveAttribute('aria-current', 'true');

    await user.keyboard('j');
    expect(card).not.toHaveAttribute('aria-current');
    expect(
      screen.getByRole('link', { name: 'Sprint 2' }).closest('li')
    ).toHaveAttribute('aria-current', 'true');

    await user.keyboard('j');
    expect(
      screen.getByRole('link', { name: 'Sprint 2' }).closest('li')
    ).toHaveAttribute('aria-current', 'true');

    await user.keyboard('k');
    expect(card).toHaveAttribute('aria-current', 'true');

    await user.keyboard('{Escape}');
    expect(card).not.toHaveAttribute('aria-current');
  });

  it('opens the highlighted cycle on Enter', async () => {
    const user = userEvent.setup();
    renderNavigable();
    await screen.findByRole('region', { name: 'Current cycle' });

    await user.keyboard('jj{Enter}');

    expect(await screen.findByTestId('detail')).toHaveTextContent(
      '/w/mine/team/ENG/cycles/cyc-2'
    );
  });

  it('reaches a past cycle only once its group is open', async () => {
    const user = userEvent.setup();
    renderNavigable();
    await screen.findByRole('region', { name: 'Current cycle' });

    await user.click(screen.getByRole('button', { name: /Past/ }));
    await user.click(document.body);
    await user.keyboard('jjj{Enter}');

    expect(await screen.findByTestId('detail')).toHaveTextContent(
      '/w/mine/team/ENG/cycles/cyc-0'
    );
  });
});

describe('edit cycle', () => {
  const future: CycleRead = {
    ...upcoming,
    cycle_id: 'cyc-9',
    name: 'Sprint 9',
    start_date: '2099-01-01',
    end_date: '2099-01-14',
    goal: null,
  };

  it('edits the name from the menu and offers to undo it', async () => {
    listCycles.mockResolvedValue({ cycles: [upcoming], next_cursor: null });
    renderPage();

    await pickAction('Sprint 2', 'Edit cycle...');
    const dialog = within(await screen.findByRole('dialog'));
    const name = dialog.getByLabelText('Name');
    await userEvent.clear(name);
    await userEvent.type(name, 'Polish');
    await userEvent.click(dialog.getByRole('button', { name: 'Save' }));

    await waitFor(() => {
      expect(updateCycle).toHaveBeenCalledWith('cyc-2', {
        team_id: 'proj-1',
        name: 'Polish',
      });
    });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    const toast = currentToasts().at(-1);
    expect(toast?.message).toBe('Polish updated');
    const action = toast?.action;
    if (action === undefined || !('run' in action)) throw new Error('no undo');
    action.run();
    await waitFor(() => {
      expect(updateCycle).toHaveBeenLastCalledWith('cyc-2', {
        team_id: 'proj-1',
        name: 'Sprint 2',
      });
    });
  });

  it('holds a started cycle to its start date and refuses past days', async () => {
    renderPage();

    await pickAction('Sprint 1', 'Edit cycle...');
    const dialog = within(await screen.findByRole('dialog'));
    expect(dialog.getByLabelText('Start date')).toBeDisabled();
    expect(dialog.getByLabelText('End date')).toBeDisabled();
  });

  it('shows the server refusal inline and stays open', async () => {
    listCycles.mockResolvedValue({ cycles: [future], next_cursor: null });
    updateCycle.mockRejectedValue(
      new ApiError({
        status: 409,
        statusText: 'Conflict',
        body: {
          error_code: 'CONFLICT',
          message: 'Extending this cycle would leave Sprint 10 with no days',
        },
        url: '/api/workspaces/ws-1/cycles/cyc-9',
        method: 'PATCH',
      })
    );
    renderPage();

    await pickAction('Sprint 9', 'Edit cycle...');
    const dialog = within(await screen.findByRole('dialog'));
    const end = dialog.getByLabelText('End date');
    expect(end).toBeEnabled();
    await userEvent.clear(end);
    await userEvent.type(end, '2099-02-01');
    await userEvent.click(dialog.getByRole('button', { name: 'Save' }));

    expect(
      await dialog.findByText(
        'Extending this cycle would leave Sprint 10 with no days'
      )
    ).toBeInTheDocument();
    expect(updateCycle).toHaveBeenCalledWith('cyc-9', {
      team_id: 'proj-1',
      end_date: '2099-02-01',
    });
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });
});

describe('end cycle today', () => {
  it('ends the current cycle after a confirm that it cannot be undone', async () => {
    listCycles.mockResolvedValue({
      cycles: [cycle, upcoming],
      next_cursor: null,
    });
    renderPage();

    await pickAction('Sprint 1', 'End cycle today');
    const dialog = within(await screen.findByRole('dialog'));
    expect(
      dialog.getByText(
        'Sprint 1 will end at the close of today. Its 2 unfinished issues will roll into the next cycle. This cannot be undone.'
      )
    ).toBeInTheDocument();
    await userEvent.click(
      dialog.getByRole('button', { name: 'End Sprint 1 today' })
    );

    await waitFor(() => {
      expect(endCycleToday).toHaveBeenCalledWith('cyc-1', 'proj-1');
    });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });

  it('is offered only on the current cycle', async () => {
    listCycles.mockResolvedValue({
      cycles: [cycle, upcoming],
      next_cursor: null,
    });
    renderPage();

    await userEvent.click(
      await screen.findByRole('button', { name: 'Sprint 2 actions' })
    );
    expect(
      screen.getByRole('menuitem', { name: 'Edit cycle...' })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('menuitem', { name: 'End cycle today' })
    ).not.toBeInTheDocument();
  });
});

describe('cycles paused and capacity', () => {
  it('draws a paused row for the days between cycles', async () => {
    listCycles.mockResolvedValue({
      cycles: [cycle, { ...upcoming, gap_before_days: 3 }],
      next_cursor: null,
    });
    renderPage();

    expect(await screen.findByTestId('cycles-paused')).toHaveTextContent(
      'Cycles paused · 3 days'
    );
  });

  it('draws no paused row when the cycles follow on', async () => {
    listCycles.mockResolvedValue({
      cycles: [cycle, { ...upcoming, gap_before_days: 0 }],
      next_cursor: null,
    });
    renderPage();

    await screen.findByRole('link', { name: 'Sprint 2' });
    expect(screen.queryByTestId('cycles-paused')).not.toBeInTheDocument();
  });

  it('dials an upcoming cycle against the last cycles', async () => {
    listCycles.mockResolvedValue({
      cycles: [cycle, upcoming],
      next_cursor: null,
    });
    renderPage();

    expect(
      await screen.findByRole('img', {
        name: 'Capacity: 4 of 5 issues, based on the last 2 cycles',
      })
    ).toBeInTheDocument();
    expect(screen.getAllByTestId('capacity-dial')).toHaveLength(1);
  });
});

describe('timeline band', () => {
  const closed: CycleRead = {
    ...upcoming,
    cycle_id: 'cyc-0',
    name: 'Sprint 0',
    start_date: '2026-08-18',
    end_date: '2026-08-31',
    status: 'completed',
    counts: { todo: 0, in_progress: 0, done: 3, cancelled: 1, total: 4 },
  };

  beforeEach(() => {
    globalThis.localStorage.clear();
    listCycles.mockResolvedValue({
      cycles: [closed, cycle, upcoming],
      next_cursor: null,
    });
  });

  it('draws past, current and upcoming cycles as bars that open them', async () => {
    renderPage();

    const band = within(await screen.findByTestId('cycle-timeline'));
    const bars = band.getAllByRole('link');
    expect(bars.map((bar) => bar.getAttribute('data-cycle-bar'))).toEqual([
      'cyc-0',
      'cyc-1',
      'cyc-2',
    ]);
    expect(
      band.getByRole('link', {
        name: 'Sprint 1, current, Sep 1 to Sep 14, 2 of 4 done, 50%',
      })
    ).toHaveAttribute('href', '/w/mine/team/ENG/cycles/cyc-1');
    expect(
      band.getByRole('link', {
        name: 'Sprint 0, completed, Aug 18 to Aug 31, 3 of 3 done, 100%',
      })
    ).toHaveAttribute('data-status', 'completed');
    expect(band.getByText('Current')).toBeInTheDocument();
    expect(band.getByTestId('timeline-today')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Past/ })).toHaveAttribute(
      'aria-expanded',
      'false'
    );
  });

  it('remembers the zoom picked from its controls', async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId('cycle-timeline');

    const band = within(screen.getByRole('region', { name: 'Cycle timeline' }));
    expect(band.getByRole('radio', { name: 'Months' })).toHaveAttribute(
      'aria-checked',
      'true'
    );
    await user.click(band.getByRole('radio', { name: 'Weeks' }));

    expect(band.getByRole('radio', { name: 'Weeks' })).toHaveAttribute(
      'aria-checked',
      'true'
    );
    expect(
      globalThis.localStorage.getItem('standupless:cycles-timeline-zoom')
    ).toBe('week');
  });

  it('rings the cycle the list highlight rests on', async () => {
    const user = userEvent.setup();
    renderNavigable();
    const band = within(await screen.findByTestId('cycle-timeline'));

    await user.keyboard('j');
    expect(band.getByRole('link', { name: /^Sprint 1,/ })).toHaveAttribute(
      'data-highlighted',
      'true'
    );

    await user.keyboard('j');
    expect(band.getByRole('link', { name: /^Sprint 1,/ })).not.toHaveAttribute(
      'data-highlighted'
    );
    expect(band.getByRole('link', { name: /^Sprint 2,/ })).toHaveAttribute(
      'data-highlighted',
      'true'
    );
  });

  it('moves focus between bars with the arrow keys and opens one on Enter', async () => {
    const user = userEvent.setup();
    renderNavigable();
    const band = within(await screen.findByTestId('cycle-timeline'));

    band.getByRole('link', { name: /^Sprint 1,/ }).focus();
    await user.keyboard('{ArrowRight}');
    expect(band.getByRole('link', { name: /^Sprint 2,/ })).toHaveFocus();
    await user.keyboard('{Home}');
    expect(band.getByRole('link', { name: /^Sprint 0,/ })).toHaveFocus();
    await user.keyboard('{Enter}');

    expect(await screen.findByTestId('detail')).toHaveTextContent(
      '/w/mine/team/ENG/cycles/cyc-0'
    );
  });
});
