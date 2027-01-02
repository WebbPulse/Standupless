/**
 * The standup page's digest date: that one typed digit by digit is the digest
 * the page ends on, and that no half typed year is ever read, though the
 * address and the digest both reach the box late. Stepping to the next digest
 * still moves the box.
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { StandupQuery } from '../../api/standup';
import DelayedRouter from '../../test/DelayedRouter';
import { typeDate } from '../../test/typeDate';
import type { TeamRead } from '../../types/Api';
import Standup from './Standup';

const getStandup =
  vi.fn<
    (workspaceId: string, teamId: string, query: StandupQuery) => unknown
  >();

const team: TeamRead = {
  id: 'team-1',
  workspace_id: 'ws-1',
  name: 'Engine',
  key_prefix: 'ENG',
  description: null,
  estimate_scale: 'off',
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
  role: 'admin',
};

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

vi.mock('../../hooks/useTeam', () => ({
  useTeam: () => ({
    team,
    teams: [team],
    workspaceId: 'ws-1',
    isLoading: false,
    notFound: false,
    error: null,
    refetch: vi.fn(),
  }),
}));

vi.mock('../../api/standup', () => ({
  getStandup: (workspaceId: string, teamId: string, query: StandupQuery) =>
    getStandup(workspaceId, teamId, query),
  getStandupSettings: () =>
    Promise.resolve({
      cadence: 'daily',
      next_digest_date: '2999-01-01',
      send_time: '09:00',
      team_id: 'team-1',
      timezone: 'UTC',
      weekday: 0,
    }),
  getStandupNote: vi.fn(),
  putStandupNote: vi.fn(),
  deleteStandupNote: vi.fn(),
}));

vi.mock('../../components/workspace/WorkspaceShell', () => ({
  default: ({
    actions,
    children,
  }: {
    actions?: ReactNode;
    children: ReactNode;
  }) => (
    <main>
      {actions}
      {children}
    </main>
  ),
}));

vi.mock('../../components/workspace/TeamTabs', () => ({
  default: () => null,
}));

vi.mock('../../components/workspace/TeamTitle', () => ({
  default: () => null,
}));

/** Opens the digest of 2026-12-30 behind an address that arrives 20 ms late. */
const openPage = async (): Promise<HTMLInputElement> => {
  render(
    <DelayedRouter
      initialEntries={['/w/mine/team/ENG/standup?date=2026-12-30']}
      delayMs={20}
    >
      <Routes>
        <Route path="/w/:slug/team/:keyPrefix/standup" element={<Standup />} />
      </Routes>
    </DelayedRouter>
  );
  await waitFor(() => {
    expect(getStandup).toHaveBeenCalled();
  });
  return screen.getByLabelText<HTMLInputElement>('Digest date');
};

/** Every date a digest was read for. */
const datesRead = (): string[] =>
  getStandup.mock.calls.map(([, , query]) => query.date ?? '');

beforeEach(() => {
  getStandup.mockReset();
  getStandup.mockImplementation(
    (_workspaceId, _teamId, query) =>
      new Promise((resolve) => {
        setTimeout(() => {
          resolve({
            cadence: 'daily',
            date: query.date ?? '2026-12-31',
            generated_at: '2026-12-30T09:00:00Z',
            people: [],
            send_time: '09:00',
            team_id: 'team-1',
            team_key: 'ENG',
            team_name: 'Engine',
            timezone: 'UTC',
            window_end: '2026-12-30T09:00:00Z',
            window_start: '2026-12-29T09:00:00Z',
          });
        }, 15);
      })
  );
});

describe('Standup digest date', () => {
  it.each([5, 60])('keeps the date typed at %i ms a key', async (keyMs) => {
    const box = await openPage();

    await typeDate(box, { month: '03', day: '15', year: '2025' }, keyMs);

    expect(box).toHaveValue('2025-03-15');
    await waitFor(() => {
      expect(datesRead().at(-1)).toBe('2025-03-15');
    });
    expect(datesRead().filter((date) => date.startsWith('0'))).toEqual([]);
    fireEvent.blur(box);
    await waitFor(() => {
      expect(box).toHaveValue('2025-03-15');
    });
  });

  it('follows the step to the next digest', async () => {
    const box = await openPage();

    await userEvent.click(screen.getByRole('button', { name: 'Next digest' }));

    await waitFor(() => {
      expect(box).toHaveValue('2026-12-31');
    });
  });
});
