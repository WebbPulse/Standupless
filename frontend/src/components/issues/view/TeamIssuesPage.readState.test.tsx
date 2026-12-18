/**
 * The team page keeps the team list read's states apart: a placeholder while
 * it is pending, a loud error with a retry when it failed with nothing held,
 * and "team not found" only once the list has loaded without the team.
 */

import { act, fireEvent, render, screen } from '@testing-library/react';
import type React from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { UseTeamResult } from '../../../hooks/useTeam';
import type { TeamRead } from '../../../types/Api';
import TeamIssuesPage from './TeamIssuesPage';
import { findPlaceholderText } from '@webbpulse/vitest-config/pending';

/** The team every test opens. */
const TEAM: TeamRead = {
  id: 'team-1',
  workspace_id: 'ws-1',
  name: 'Engineering',
  key_prefix: 'ENG',
  description: null,
  estimate_scale: 'fibonacci',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
  role: 'member',
};

const useTeamMock = vi.fn<() => UseTeamResult>();

vi.mock('../../../hooks/useTeam', () => ({
  useTeam: () => useTeamMock(),
}));

vi.mock('../../../hooks/useWorkspace', () => ({
  useWorkspace: () => ({ workspace: { id: 'ws-1', role: 'member' } }),
}));

vi.mock('../../../hooks/useSubTeamRollUp', () => ({
  useSubTeamRollUp: () => ({
    subTeams: [],
    rollUp: false,
    toggle: () => undefined,
  }),
}));

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

vi.mock('../../workspace/WorkspaceShell', () => ({
  default: ({ children }: { children?: React.ReactNode }) => (
    <div>{children}</div>
  ),
}));

vi.mock('./IssueViewPage', () => ({
  default: () => <p>issue view</p>,
}));

/** The team hook's answer with the overrides given. */
const teamResult = (over: Partial<UseTeamResult>): UseTeamResult => ({
  team: null,
  teams: [],
  workspaceId: 'ws-1',
  isLoading: true,
  notFound: false,
  error: null,
  refetch: () => Promise.resolve(),
  ...over,
});

/** Opens the team's list at `/w/ENG`. */
const open = (): void => {
  render(
    <MemoryRouter initialEntries={['/w/ENG']}>
      <Routes>
        <Route
          path="/:slug/:keyPrefix"
          element={<TeamIssuesPage layout="list" />}
        />
      </Routes>
    </MemoryRouter>
  );
};

beforeEach(() => {
  useTeamMock.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('TeamIssuesPage while the team list read', () => {
  it('is pending, holds a placeholder and says nothing about a missing team', () => {
    vi.useFakeTimers();
    useTeamMock.mockReturnValue(teamResult({}));
    open();
    const placeholder = screen
      .getByRole('status', { name: 'Loading team' })
      .closest('[data-pending]');
    expect(placeholder).toHaveAttribute('data-pending', 'held');
    act(() => {
      vi.advanceTimersByTime(150);
    });
    expect(placeholder).toHaveAttribute('data-pending', 'shown');
    expect(findPlaceholderText(document.body)).toEqual([]);
    expect(screen.queryByText(/No team in this workspace/)).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('failed, shows a loud error with a retry and no loading state', () => {
    const refetch = vi.fn(() => Promise.resolve());
    const consoleError = vi
      .spyOn(console, 'error')
      .mockImplementation(() => undefined);
    useTeamMock.mockReturnValue(
      teamResult({ error: new Error('Not Found'), refetch })
    );
    open();
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Could not load this team.'
    );
    expect(screen.queryByRole('status', { name: 'Loading team' })).toBeNull();
    expect(screen.queryByText(/No team in this workspace/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(refetch).toHaveBeenCalledTimes(1);
    consoleError.mockRestore();
  });

  it('loaded without the team, says so', () => {
    useTeamMock.mockReturnValue(
      teamResult({ isLoading: false, notFound: true, teams: [TEAM] })
    );
    open();
    expect(screen.getByText(/No team in this workspace/)).toBeInTheDocument();
  });
});
