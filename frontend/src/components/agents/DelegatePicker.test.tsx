/**
 * The delegate picker: it offers only active agents, sets and clears the
 * delegate, and shows the chosen delegate with the Agent badge.
 */

import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { WorkspaceAgent } from '../../api/agentSessions';
import DelegatePicker from './DelegatePicker';

const listWorkspaceAgents = vi.fn<() => Promise<WorkspaceAgent[]>>();

vi.mock('../../api/agentSessions', async () => {
  const actual = await vi.importActual<
    typeof import('../../api/agentSessions')
  >('../../api/agentSessions');
  return {
    ...actual,
    listWorkspaceAgents: () => listWorkspaceAgents(),
  };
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

const agents: WorkspaceAgent[] = [
  {
    id: 'agent-1',
    name: 'claude',
    full_name: 'Claude',
    avatar_url: null,
    status: 'active',
  },
  {
    id: 'agent-2',
    name: 'old-bot',
    full_name: '',
    avatar_url: null,
    status: 'suspended',
  },
];

beforeEach(() => {
  listWorkspaceAgents.mockReset();
  listWorkspaceAgents.mockResolvedValue(agents);
});

describe('DelegatePicker', () => {
  it('offers only active agents and sets the picked one', async () => {
    const onChange = vi.fn<(agentId: string | null) => void>();
    render(
      <DelegatePicker workspaceId="ws-1" value={null} onChange={onChange} />
    );

    await userEvent.click(
      screen.getByRole('button', { name: 'Delegate: No delegate' })
    );
    expect(
      await screen.findByRole('option', { name: /Claude/ })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('option', { name: /old-bot/ })
    ).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('option', { name: /Claude/ }));
    expect(onChange).toHaveBeenCalledWith('agent-1');
  });

  it('shows the delegate with the Agent badge and clears it', async () => {
    const onChange = vi.fn<(agentId: string | null) => void>();
    render(
      <DelegatePicker workspaceId="ws-1" value="agent-1" onChange={onChange} />
    );

    const trigger = await screen.findByRole('button', {
      name: 'Delegate: Claude, agent',
    });
    expect(trigger).toHaveTextContent('Agent');

    await userEvent.click(trigger);
    await userEvent.click(
      await screen.findByRole('option', { name: /No delegate/ })
    );
    expect(onChange).toHaveBeenCalledWith(null);
  });

  it('does not open for a read only caller', () => {
    render(
      <DelegatePicker
        workspaceId="ws-1"
        value={null}
        onChange={vi.fn<(agentId: string | null) => void>()}
        disabled
      />
    );
    expect(
      screen.getByRole('button', { name: 'Delegate: No delegate' })
    ).toBeDisabled();
  });
});
