/**
 * The escalation policies section. Covers a new policy sending its steps in
 * order, editing keeping what the form did not change, delete asking first and
 * showing a refusal, an invalid wait blocking the save, and a reader seeing the
 * policies without controls.
 */

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  EscalationPolicyBody,
  EscalationPolicyListRead,
  EscalationPolicyRead,
  OncallScheduleListRead,
  TeamMemberRead,
} from '../../types/Api';
import EscalationPoliciesSection from './EscalationPoliciesSection';

const listEscalationPolicies = vi.fn<() => Promise<EscalationPolicyListRead>>();
const createEscalationPolicy =
  vi.fn<(body: EscalationPolicyBody) => Promise<EscalationPolicyRead>>();
const updateEscalationPolicy =
  vi.fn<
    (id: string, body: EscalationPolicyBody) => Promise<EscalationPolicyRead>
  >();
const deleteEscalationPolicy = vi.fn<(id: string) => Promise<void>>();

vi.mock('../../api/escalation', () => ({
  listEscalationPolicies: () => listEscalationPolicies(),
  createEscalationPolicy: (
    _w: string,
    _t: string,
    body: EscalationPolicyBody
  ) => createEscalationPolicy(body),
  updateEscalationPolicy: (
    _w: string,
    _t: string,
    id: string,
    body: EscalationPolicyBody
  ) => updateEscalationPolicy(id, body),
  deleteEscalationPolicy: (_w: string, _t: string, id: string) =>
    deleteEscalationPolicy(id),
}));

vi.mock('../../api/oncall', () => ({
  listOncallSchedules: (): Promise<OncallScheduleListRead> =>
    Promise.resolve({
      schedules: [
        {
          id: 'sch-1',
          team_id: 'team-1',
          name: 'Platform on-call',
          description: '',
          timezone: 'UTC',
          layers: [],
          created_by: 'u-1',
          created_at: '2026-12-01T00:00:00Z',
          updated_at: '2026-12-01T00:00:00Z',
        },
      ],
    }),
}));

vi.mock('../../api/teams', () => ({
  listTeamMembers: (): Promise<TeamMemberRead[]> =>
    Promise.resolve([
      {
        user_id: 'u-1',
        email: 'ada@example.com',
        display_name: 'ada',
        full_name: 'Ada',
        role: 'member',
        added_at: '2026-10-01T00:00:00Z',
      },
    ]),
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

const policy: EscalationPolicyRead = {
  id: 'pol-1',
  team_id: 'team-1',
  name: 'Production',
  description: 'Customer facing',
  steps: [
    { targets: [{ kind: 'schedule', id: 'sch-1' }], delay_minutes: 15 },
    {
      targets: [
        { kind: 'user', id: 'u-1' },
        { kind: 'user', id: 'u-gone' },
      ],
      delay_minutes: 1,
    },
  ],
  repeat: 2,
  created_by: 'u-1',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
};

/**
 * Renders the section for one team.
 *
 * @param canEdit - Whether the caller may edit.
 */
const show = (canEdit = true): void => {
  render(
    <EscalationPoliciesSection
      workspaceId="ws-1"
      teamId="team-1"
      canEdit={canEdit}
    />
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  listEscalationPolicies.mockResolvedValue({ escalation_policies: [policy] });
  createEscalationPolicy.mockResolvedValue(policy);
  updateEscalationPolicy.mockResolvedValue(policy);
  deleteEscalationPolicy.mockResolvedValue(undefined);
});

describe('EscalationPoliciesSection', () => {
  it('describes each step, its wait and the repeats', async () => {
    show();
    const steps = await screen.findByRole('list', { name: 'Production steps' });
    await waitFor(() => {
      expect(steps).toHaveTextContent(
        '1. Notify Platform on-call, then wait 15 minutes'
      );
      expect(steps).toHaveTextContent(
        '2. Notify Ada, someone outside this team, then wait 1 minute'
      );
    });
    expect(screen.getByText('Repeats 2 times.')).toBeInTheDocument();
  });

  it('creates a policy with its steps in order', async () => {
    const user = userEvent.setup();
    listEscalationPolicies.mockResolvedValue({ escalation_policies: [] });
    show();
    await user.click(await screen.findByRole('button', { name: 'New policy' }));
    const save = screen.getByRole('button', { name: 'Create policy' });
    await user.type(screen.getByLabelText('Policy name'), ' Nights ');
    expect(save).toBeDisabled();

    await screen.findByRole('option', { name: 'Platform on-call' });
    await user.selectOptions(
      screen.getByLabelText('Add who Step 1 notifies'),
      'Platform on-call'
    );
    await user.click(screen.getByRole('button', { name: 'Add step' }));
    await user.selectOptions(
      screen.getByLabelText('Add who Step 2 notifies'),
      'Ada'
    );
    const second = within(screen.getByRole('group', { name: 'Step 2' }));
    const wait = second.getByLabelText('Minutes to wait');
    await user.clear(wait);
    expect(save).toBeDisabled();
    await user.type(wait, '5');
    await user.click(save);

    await waitFor(() => {
      expect(createEscalationPolicy).toHaveBeenCalledWith({
        name: 'Nights',
        description: '',
        steps: [
          { targets: [{ kind: 'schedule', id: 'sch-1' }], delay_minutes: 30 },
          { targets: [{ kind: 'user', id: 'u-1' }], delay_minutes: 5 },
        ],
        repeat: 0,
      });
    });
    expect(
      await screen.findByRole('button', { name: 'New policy' })
    ).toBeInTheDocument();
  });

  it('keeps what an edit did not change', async () => {
    const user = userEvent.setup();
    show();
    await user.click(
      await screen.findByRole('button', { name: 'Edit Production policy' })
    );
    await user.click(screen.getByRole('button', { name: 'Remove Step 1' }));
    await user.click(screen.getByRole('button', { name: 'Save policy' }));
    await waitFor(() => {
      expect(updateEscalationPolicy).toHaveBeenCalledWith('pol-1', {
        name: 'Production',
        description: 'Customer facing',
        steps: [policy.steps[1]],
        repeat: 2,
      });
    });
  });

  it('keeps the draft and says why when a save is refused', async () => {
    const user = userEvent.setup();
    updateEscalationPolicy.mockRejectedValue(new Error('refused'));
    show();
    await user.click(
      await screen.findByRole('button', { name: 'Edit Production policy' })
    );
    await user.click(screen.getByRole('button', { name: 'Save policy' }));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.getByLabelText('Policy name')).toHaveValue('Production');
  });

  it('asks before deleting and shows a refusal', async () => {
    const user = userEvent.setup();
    deleteEscalationPolicy.mockRejectedValue(new Error('refused'));
    show();
    const remove = await screen.findByRole('button', {
      name: 'Delete Production policy',
    });
    await user.click(remove);
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(deleteEscalationPolicy).not.toHaveBeenCalled();

    await user.click(
      screen.getByRole('button', { name: 'Delete Production policy' })
    );
    await user.click(screen.getByRole('button', { name: 'Delete' }));
    expect(deleteEscalationPolicy).toHaveBeenCalledWith('pol-1');
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });

  it('shows a reader the policies and no controls', async () => {
    show(false);
    expect(await screen.findByText('Production')).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
