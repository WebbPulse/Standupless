/**
 * The on-call section. Covers an empty team offering a new schedule; a new
 * schedule sending its layer with people in turn order; editing a schedule
 * sending its layers whole; editing an override saving the new window before
 * removing the old one; and a reader seeing no controls.
 */

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  OncallOverrideCreate,
  OncallOverrideListRead,
  OncallOverrideRead,
  OncallScheduleCreate,
  OncallScheduleListRead,
  OncallScheduleRead,
  OncallScheduleUpdate,
  OncallTimelineRead,
  TeamMemberRead,
} from '../../types/Api';
import OncallSection from './OncallSection';

const listOncallSchedules = vi.fn<() => Promise<OncallScheduleListRead>>();
const createOncallSchedule =
  vi.fn<(body: OncallScheduleCreate) => Promise<OncallScheduleRead>>();
const updateOncallSchedule =
  vi.fn<
    (id: string, body: OncallScheduleUpdate) => Promise<OncallScheduleRead>
  >();
const deleteOncallSchedule = vi.fn<(id: string) => Promise<void>>();
const listOncallOverrides = vi.fn<() => Promise<OncallOverrideListRead>>();
const createOncallOverride =
  vi.fn<
    (id: string, body: OncallOverrideCreate) => Promise<OncallOverrideRead>
  >();
const deleteOncallOverride =
  vi.fn<(id: string, overrideId: string) => Promise<void>>();
const getOncallTimeline = vi.fn<() => Promise<OncallTimelineRead>>();
const order: string[] = [];

vi.mock('../../api/oncall', () => ({
  listOncallSchedules: () => listOncallSchedules(),
  createOncallSchedule: (_w: string, _t: string, body: OncallScheduleCreate) =>
    createOncallSchedule(body),
  updateOncallSchedule: (
    _w: string,
    _t: string,
    id: string,
    body: OncallScheduleUpdate
  ) => updateOncallSchedule(id, body),
  deleteOncallSchedule: (_w: string, _t: string, id: string) =>
    deleteOncallSchedule(id),
  listOncallOverrides: () => listOncallOverrides(),
  createOncallOverride: (
    _w: string,
    _t: string,
    id: string,
    body: OncallOverrideCreate
  ) => createOncallOverride(id, body),
  deleteOncallOverride: (
    _w: string,
    _t: string,
    id: string,
    overrideId: string
  ) => deleteOncallOverride(id, overrideId),
  getOncallTimeline: () => getOncallTimeline(),
}));

/**
 * A team member with a name.
 *
 * @param id - The user id.
 * @param name - The written name.
 * @returns The member.
 */
const member = (id: string, name: string): TeamMemberRead => ({
  user_id: id,
  email: `${id}@example.com`,
  display_name: null,
  full_name: name,
  role: 'member',
  added_at: '2026-10-01T00:00:00Z',
});

vi.mock('../../api/teams', () => ({
  listTeamMembers: () =>
    Promise.resolve([member('u-1', 'Ada'), member('u-2', 'Grace')]),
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

const later = (days: number): string =>
  new Date(Date.now() + days * 24 * 60 * 60 * 1000).toISOString();

const schedule: OncallScheduleRead = {
  id: 'sch-1',
  team_id: 'team-1',
  name: 'Platform',
  description: '',
  timezone: 'Europe/London',
  layers: [
    {
      layer_id: 'l-1',
      name: 'Primary',
      participants: [
        { kind: 'user', id: 'u-1' },
        { kind: 'user', id: 'u-2' },
      ],
      rotation_days: 7,
      handoff_time: '09:00',
      starts_on: '2026-12-01',
      restriction: null,
    },
  ],
  created_by: 'u-1',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
};

const override: OncallOverrideRead = {
  id: 'ov-1',
  schedule_id: 'sch-1',
  user_id: 'u-2',
  starts_at: later(1),
  ends_at: later(2),
  created_by: 'u-1',
  created_at: '2026-12-01T00:00:00Z',
};

beforeEach(() => {
  order.length = 0;
  for (const mock of [
    listOncallSchedules,
    createOncallSchedule,
    updateOncallSchedule,
    deleteOncallSchedule,
    listOncallOverrides,
    createOncallOverride,
    deleteOncallOverride,
    getOncallTimeline,
  ]) {
    mock.mockReset();
  }
  listOncallSchedules.mockResolvedValue({ schedules: [schedule] });
  listOncallOverrides.mockResolvedValue({ overrides: [override] });
  getOncallTimeline.mockResolvedValue({
    schedule_id: 'sch-1',
    timezone: 'Europe/London',
    starts_at: later(0),
    ends_at: later(14),
    spans: [],
    layers: [{ layer_id: 'l-1', name: 'Primary', spans: [] }],
    overrides: [],
  });
  createOncallSchedule.mockResolvedValue({ ...schedule, id: 'sch-2' });
  updateOncallSchedule.mockResolvedValue(schedule);
  createOncallOverride.mockImplementation(() => {
    order.push('create');
    return Promise.resolve({ ...override, id: 'ov-2' });
  });
  deleteOncallOverride.mockImplementation(() => {
    order.push('delete');
    return Promise.resolve();
  });
});

describe('OncallSection', () => {
  it('creates a schedule with a layer of people in turn order', async () => {
    const user = userEvent.setup();
    listOncallSchedules.mockResolvedValue({ schedules: [] });
    render(<OncallSection workspaceId="ws-1" teamId="team-1" canEdit />);

    await user.click(
      await screen.findByRole('button', { name: 'New schedule' })
    );
    await user.type(screen.getByLabelText('Schedule name'), 'Support');
    const timezone = screen.getByLabelText('Timezone');
    await user.clear(timezone);
    await user.type(timezone, 'America/New_York');
    const add = screen.getByRole('combobox', {
      name: 'Add a person to Layer 1',
    });
    await waitFor(() => {
      expect(
        within(add).getByRole('option', { name: 'Grace' })
      ).toBeInTheDocument();
    });
    await user.selectOptions(add, 'u-2');
    await user.selectOptions(add, 'u-1');
    await user.click(screen.getByRole('button', { name: 'Create schedule' }));

    await waitFor(() => {
      expect(createOncallSchedule).toHaveBeenCalledTimes(1);
    });
    const body = createOncallSchedule.mock.calls[0]?.[0];
    expect(body?.name).toBe('Support');
    expect(body?.timezone).toBe('America/New_York');
    expect(body?.layers?.[0]?.participants).toEqual([
      { kind: 'user', id: 'u-2' },
      { kind: 'user', id: 'u-1' },
    ]);
    expect(body?.layers?.[0]?.rotation_days).toBe(7);
    expect(body?.layers?.[0]?.restriction).toBeNull();
  });

  it('saves an edited schedule with its layers kept by id', async () => {
    const user = userEvent.setup();
    render(<OncallSection workspaceId="ws-1" teamId="team-1" canEdit />);

    await user.click(
      await screen.findByRole('button', { name: 'Edit Platform schedule' })
    );
    await user.click(
      screen.getByRole('checkbox', { name: 'Only on chosen days and hours' })
    );
    await user.click(screen.getByRole('button', { name: 'Save schedule' }));

    await waitFor(() => {
      expect(updateOncallSchedule).toHaveBeenCalledTimes(1);
    });
    const [id, body] = updateOncallSchedule.mock.calls[0] ?? [];
    expect(id).toBe('sch-1');
    expect(body?.layers?.[0]?.layer_id).toBe('l-1');
    expect(body?.layers?.[0]?.restriction).toEqual({
      weekdays: [0, 1, 2, 3, 4],
      start: '09:00',
      end: '17:00',
    });
  });

  it('saves an edited override before removing the old one', async () => {
    const user = userEvent.setup();
    render(<OncallSection workspaceId="ws-1" teamId="team-1" canEdit />);

    await user.click(
      await screen.findByRole('button', { name: 'Edit override for Grace' })
    );
    await user.selectOptions(screen.getByLabelText('Who covers'), 'u-1');
    await user.click(screen.getByRole('button', { name: 'Save override' }));

    await waitFor(() => {
      expect(deleteOncallOverride).toHaveBeenCalledWith('sch-1', 'ov-1');
    });
    expect(createOncallOverride.mock.calls[0]?.[1].user_id).toBe('u-1');
    expect(order).toEqual(['create', 'delete']);
  });

  it('shows a reader the timeline without any controls', async () => {
    render(
      <OncallSection workspaceId="ws-1" teamId="team-1" canEdit={false} />
    );

    expect(
      await screen.findByRole('group', { name: 'On-call timeline' })
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New schedule' })).toBeNull();
    expect(
      screen.queryByRole('button', { name: 'Edit Platform schedule' })
    ).toBeNull();
    expect(screen.queryByRole('button', { name: 'New override' })).toBeNull();
  });
});
