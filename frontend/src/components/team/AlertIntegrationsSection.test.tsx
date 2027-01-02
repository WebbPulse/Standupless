/**
 * The alert integrations section. Covers create and rotate showing the key
 * until it is dismissed and never again, rotate and delete asking first, an
 * edit keeping its routes, a refusal being shown, a team with no policy being
 * told to add one, and a reader seeing no controls.
 */

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  AlertIntegrationBody,
  AlertIntegrationListRead,
  AlertIntegrationRead,
  AlertIntegrationWithSecret,
  EscalationPolicyListRead,
  EscalationPolicyRead,
} from '../../types/Api';
import AlertIntegrationsSection from './AlertIntegrationsSection';

const listAlertIntegrations = vi.fn<() => Promise<AlertIntegrationListRead>>();
const createAlertIntegration =
  vi.fn<(body: AlertIntegrationBody) => Promise<AlertIntegrationWithSecret>>();
const updateAlertIntegration =
  vi.fn<
    (id: string, body: AlertIntegrationBody) => Promise<AlertIntegrationRead>
  >();
const rotateAlertIntegrationKey =
  vi.fn<(id: string) => Promise<AlertIntegrationWithSecret>>();
const deleteAlertIntegration = vi.fn<(id: string) => Promise<void>>();
const listEscalationPolicies = vi.fn<() => Promise<EscalationPolicyListRead>>();

vi.mock('../../api/alertIntegrations', () => ({
  listAlertIntegrations: () => listAlertIntegrations(),
  createAlertIntegration: (
    _w: string,
    _t: string,
    body: AlertIntegrationBody
  ) => createAlertIntegration(body),
  updateAlertIntegration: (
    _w: string,
    _t: string,
    id: string,
    body: AlertIntegrationBody
  ) => updateAlertIntegration(id, body),
  rotateAlertIntegrationKey: (_w: string, _t: string, id: string) =>
    rotateAlertIntegrationKey(id),
  deleteAlertIntegration: (_w: string, _t: string, id: string) =>
    deleteAlertIntegration(id),
}));

vi.mock('../../api/escalation', () => ({
  listEscalationPolicies: () => listEscalationPolicies(),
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

/**
 * An escalation policy with one step.
 *
 * @param id - The policy's id.
 * @param name - The policy's name.
 * @returns The policy.
 */
const policy = (id: string, name: string): EscalationPolicyRead => ({
  id,
  team_id: 'team-1',
  name,
  description: '',
  steps: [{ targets: [{ kind: 'user', id: 'u-1' }], delay_minutes: 30 }],
  repeat: 0,
  created_by: 'u-1',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
});

const integration: AlertIntegrationRead = {
  integration_id: 'int-1',
  team_id: 'team-1',
  name: 'Uptime',
  default_policy_id: 'pol-1',
  routes: [{ severities: ['critical'], policy_id: 'pol-2' }],
  key_id: 'key-1',
  key_prefix: 'example_ab',
  created_by: 'u-1',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
};

/** Renders the section for one team. */
const show = (canEdit = true): void => {
  render(
    <AlertIntegrationsSection
      workspaceId="ws-1"
      teamId="team-1"
      canEdit={canEdit}
    />
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  listAlertIntegrations.mockResolvedValue({ integrations: [integration] });
  listEscalationPolicies.mockResolvedValue({
    escalation_policies: [
      policy('pol-1', 'Daytime'),
      policy('pol-2', 'Urgent'),
    ],
  });
  createAlertIntegration.mockResolvedValue({
    ...integration,
    secret: 'example-created',
  });
  updateAlertIntegration.mockResolvedValue(integration);
  rotateAlertIntegrationKey.mockResolvedValue({
    ...integration,
    secret: 'example-rotated',
  });
  deleteAlertIntegration.mockResolvedValue(undefined);
});

describe('AlertIntegrationsSection', () => {
  it('creates an integration and shows its key until dismissed', async () => {
    const user = userEvent.setup();
    show();
    await user.click(
      await screen.findByRole('button', { name: 'New integration' })
    );
    await user.type(screen.getByLabelText('Integration name'), 'Uptime');
    await user.selectOptions(screen.getByLabelText('Critical'), 'Urgent');
    await user.click(
      screen.getByRole('button', { name: 'Create integration' })
    );

    expect(await screen.findByText('example-created')).toBeInTheDocument();
    expect(createAlertIntegration).toHaveBeenCalledWith({
      name: 'Uptime',
      default_policy_id: 'pol-1',
      routes: [{ severities: ['critical'], policy_id: 'pol-2' }],
    });
    expect(
      screen.getByRole('button', { name: 'Copy key' })
    ).toBeInTheDocument();
    expect(screen.getByRole('status')).not.toHaveTextContent('example-created');

    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByText('example-created')).not.toBeInTheDocument();
  });

  it('asks before rotating, then shows the new key once', async () => {
    const user = userEvent.setup();
    show();
    await user.click(
      await screen.findByRole('button', { name: 'Rotate the Uptime key' })
    );
    expect(screen.getByRole('alertdialog')).toHaveTextContent(
      'The old key stops working right away'
    );
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(rotateAlertIntegrationKey).not.toHaveBeenCalled();

    await user.click(
      screen.getByRole('button', { name: 'Rotate the Uptime key' })
    );
    await user.click(screen.getByRole('button', { name: 'Rotate key' }));
    expect(await screen.findByText('example-rotated')).toBeInTheDocument();
    expect(rotateAlertIntegrationKey).toHaveBeenCalledWith('int-1');
    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByText('example-rotated')).not.toBeInTheDocument();
  });

  it('asks before deleting and shows a refusal', async () => {
    const user = userEvent.setup();
    deleteAlertIntegration.mockRejectedValue(new Error('refused'));
    show();
    await user.click(
      await screen.findByRole('button', { name: 'Delete Uptime integration' })
    );
    expect(screen.getByRole('alertdialog')).toHaveTextContent(
      'Its key stops working right away'
    );
    expect(deleteAlertIntegration).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Delete' }));
    expect(deleteAlertIntegration).toHaveBeenCalledWith('int-1');
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });

  it('keeps the routes an edit did not change', async () => {
    const user = userEvent.setup();
    show();
    await user.click(
      await screen.findByRole('button', { name: 'Edit Uptime integration' })
    );
    const name = await screen.findByLabelText('Integration name');
    await user.clear(name);
    await user.type(name, 'Site checks');
    await user.click(screen.getByRole('button', { name: 'Save integration' }));
    await waitFor(() => {
      expect(updateAlertIntegration).toHaveBeenCalledWith('int-1', {
        name: 'Site checks',
        default_policy_id: 'pol-1',
        routes: [{ severities: ['critical'], policy_id: 'pol-2' }],
      });
    });
  });

  it('will not save an integration whose policy was deleted', async () => {
    const user = userEvent.setup();
    listEscalationPolicies.mockResolvedValue({
      escalation_policies: [policy('pol-2', 'Urgent')],
    });
    show();
    expect(
      await screen.findByText(/Default policy: Deleted policy/)
    ).toBeInTheDocument();
    await user.click(
      screen.getByRole('button', { name: 'Edit Uptime integration' })
    );
    const save = screen.getByRole('button', { name: 'Save integration' });
    expect(save).toBeDisabled();
    await user.selectOptions(
      screen.getByRole('combobox', { name: 'Default policy' }),
      'Urgent'
    );
    expect(save).toBeEnabled();
  });

  it('asks for an escalation policy when the team has none', async () => {
    listAlertIntegrations.mockResolvedValue({ integrations: [] });
    listEscalationPolicies.mockResolvedValue({ escalation_policies: [] });
    show();
    expect(
      await screen.findByText(/Add an escalation policy first/)
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'New integration' })
    ).not.toBeInTheDocument();
  });

  it('shows a reader the integrations and no controls', async () => {
    show(false);
    expect(await screen.findByText('Uptime')).toBeInTheDocument();
    expect(await screen.findByText('Critical: Urgent')).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
