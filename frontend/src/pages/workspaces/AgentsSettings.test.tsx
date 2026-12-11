/**
 * The agents settings page. Pins that only an admin reaches the list and nothing
 * is fetched for anyone else, that an agent is listed with its Agent badge and
 * status, that creating one sends its handle and surfaces the plan's agent limit
 * in the server's words, that an edit sends only what changed, that deactivating
 * asks first, and that an agent key's secret is shown exactly once and never in
 * the key list, and that an agent's webhook is set up with an https URL, its
 * signing secret shown once, and can be rotated, disabled and deleted.
 */

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '@webbpulse/api-client';
import type { WorkspaceContextType } from '../../contexts/WorkspaceContextDefinition';
import type {
  AgentApiKeyCreate,
  AgentCreate,
  AgentRead,
  AgentUpdate,
  ApiKeyCreatedRead,
  AgentWebhookRead,
  AgentWebhookWrite,
  ApiKeyRead,
  WorkspaceRead,
  WorkspaceRole,
} from '../../types/Api';
import AgentsSettings from './AgentsSettings';

const listAgents = vi.fn<() => Promise<AgentRead[]>>();
const createAgent = vi.fn<(body: AgentCreate) => Promise<AgentRead>>();
const updateAgent =
  vi.fn<(agentId: string, body: AgentUpdate) => Promise<AgentRead>>();
const deactivateAgent = vi.fn<(agentId: string) => Promise<void>>();
const listAgentApiKeys = vi.fn<(agentId: string) => Promise<ApiKeyRead[]>>();
const createAgentApiKey =
  vi.fn<
    (agentId: string, body: AgentApiKeyCreate) => Promise<ApiKeyCreatedRead>
  >();
const revokeAgentApiKey =
  vi.fn<(agentId: string, keyId: string) => Promise<void>>();
const getAgentWebhook =
  vi.fn<(agentId: string) => Promise<AgentWebhookRead | null>>();
const saveAgentWebhook =
  vi.fn<
    (agentId: string, body: AgentWebhookWrite) => Promise<AgentWebhookRead>
  >();
const rotateAgentWebhookSecret =
  vi.fn<(agentId: string) => Promise<AgentWebhookRead>>();
const deleteAgentWebhook = vi.fn<(agentId: string) => Promise<void>>();

vi.mock('../../api/agents', () => ({
  listAgents: () => listAgents(),
  createAgent: (_workspaceId: string, body: AgentCreate) => createAgent(body),
  updateAgent: (_workspaceId: string, agentId: string, body: AgentUpdate) =>
    updateAgent(agentId, body),
  deactivateAgent: (_workspaceId: string, agentId: string) =>
    deactivateAgent(agentId),
  listAgentApiKeys: (_workspaceId: string, agentId: string) =>
    listAgentApiKeys(agentId),
  createAgentApiKey: (
    _workspaceId: string,
    agentId: string,
    body: AgentApiKeyCreate
  ) => createAgentApiKey(agentId, body),
  revokeAgentApiKey: (_workspaceId: string, agentId: string, keyId: string) =>
    revokeAgentApiKey(agentId, keyId),
  getAgentWebhook: (_workspaceId: string, agentId: string) =>
    getAgentWebhook(agentId),
  saveAgentWebhook: (
    _workspaceId: string,
    agentId: string,
    body: AgentWebhookWrite
  ) => saveAgentWebhook(agentId, body),
  rotateAgentWebhookSecret: (_workspaceId: string, agentId: string) =>
    rotateAgentWebhookSecret(agentId),
  deleteAgentWebhook: (_workspaceId: string, agentId: string) =>
    deleteAgentWebhook(agentId),
}));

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

/**
 * A resolved workspace context with the caller holding `role`.
 *
 * @param role - The caller's workspace role.
 * @returns The context.
 */
const resolved = (role: WorkspaceRole): WorkspaceContextType => {
  const workspace: WorkspaceRead = {
    id: 'ws-1',
    name: 'Engineering',
    slug: 'engineering',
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

/**
 * One agent in the shape the contract answers with.
 *
 * @param over - The fields to change.
 * @returns The agent.
 */
const agent = (over: Partial<AgentRead> = {}): AgentRead => ({
  id: 'agent-1',
  name: 'omnissiah',
  full_name: 'Omnissiah',
  description: 'Runs the triage loop',
  avatar_url: null,
  status: 'active',
  joined_at: '2026-12-01T00:00:00Z',
  created_at: '2026-12-01T00:00:00Z',
  ...over,
});

/**
 * One agent key row in the shape the contract answers with.
 *
 * @param over - The fields to change.
 * @returns The key.
 */
const key = (over: Partial<ApiKeyRead> = {}): ApiKeyRead => ({
  key_id: 'key-1',
  name: 'Staging',
  kind: 'agent',
  prefix: 'wpk_abcd1234',
  scopes: ['issues:read'],
  created_by: 'user-1',
  created_at: '2026-12-01T00:00:00Z',
  expires_at: null,
  last_used_at: null,
  revoked_at: null,
  ...over,
});

/**
 * One agent webhook in the shape the contract answers with.
 *
 * @param over - The fields to change.
 * @returns The webhook.
 */
const webhook = (over: Partial<AgentWebhookRead> = {}): AgentWebhookRead => ({
  agent_id: 'agent-1',
  url: 'https://agent.example.com/events',
  enabled: true,
  secret_hint: 'abcd',
  created_by: 'user-1',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
  last_status: null,
  last_delivery_at: null,
  consecutive_failures: 0,
  disabled_reason: null,
  disabled_at: null,
  secret: null,
  ...over,
});

/**
 * Mounts the page inside a router, which the shell requires.
 *
 * @returns The render result.
 */
const renderPage = () =>
  render(
    <MemoryRouter>
      <AgentsSettings />
    </MemoryRouter>
  );

beforeEach(() => {
  for (const mock of [
    listAgents,
    createAgent,
    updateAgent,
    deactivateAgent,
    listAgentApiKeys,
    createAgentApiKey,
    revokeAgentApiKey,
    getAgentWebhook,
    saveAgentWebhook,
    rotateAgentWebhookSecret,
    deleteAgentWebhook,
    useWorkspaceMock,
  ]) {
    mock.mockReset();
  }
  useWorkspaceMock.mockReturnValue(resolved('admin'));
  listAgents.mockResolvedValue([agent()]);
  createAgent.mockResolvedValue(agent({ id: 'agent-2', name: 'scout' }));
  updateAgent.mockResolvedValue(agent({ name: 'renamed' }));
  deactivateAgent.mockResolvedValue(undefined);
  listAgentApiKeys.mockResolvedValue([key()]);
  createAgentApiKey.mockResolvedValue({
    ...key({ key_id: 'key-2', name: 'Prod' }),
    secret: 'wpk_agent_plaintext',
  });
  revokeAgentApiKey.mockResolvedValue(undefined);
  getAgentWebhook.mockResolvedValue(null);
  saveAgentWebhook.mockResolvedValue(webhook());
  rotateAgentWebhookSecret.mockResolvedValue(
    webhook({ secret: 'whsec_rotated', secret_hint: 'ated' })
  );
  deleteAgentWebhook.mockResolvedValue(undefined);
});

describe('who reaches the page', () => {
  it.each(['member', 'guest'] as const)(
    'tells a %s it is for admins and fetches nothing',
    (role) => {
      useWorkspaceMock.mockReturnValue(resolved(role));
      renderPage();

      expect(
        screen.getByText('Only workspace owners and admins can manage agents.')
      ).toBeInTheDocument();
      expect(listAgents).not.toHaveBeenCalled();
    }
  );
});

describe('the agent list', () => {
  it('shows an agent with its handle, Agent badge, status and name', async () => {
    renderPage();

    const list = await screen.findByRole('list', { name: 'Agents' });
    expect(within(list).getByText('omnissiah')).toBeInTheDocument();
    expect(within(list).getByText('Agent')).toBeInTheDocument();
    expect(within(list).getByText('Active')).toBeInTheDocument();
    expect(within(list).getByText('Omnissiah')).toBeInTheDocument();
  });

  it('says a suspended agent is suspended', async () => {
    listAgents.mockResolvedValue([agent({ status: 'suspended' })]);
    renderPage();

    expect(await screen.findByText('Suspended')).toBeInTheDocument();
  });

  it('says so when there are none', async () => {
    listAgents.mockResolvedValue([]);
    renderPage();

    expect(
      await screen.findByText('This workspace has no agents yet.')
    ).toBeInTheDocument();
  });
});

describe('creating an agent', () => {
  it('sends the handle and leaves blank optional fields out', async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText('omnissiah');

    await user.type(screen.getByLabelText('Handle'), ' scout ');
    await user.click(screen.getByRole('button', { name: 'Create agent' }));

    await waitFor(() => {
      expect(createAgent).toHaveBeenCalledWith({ name: 'scout' });
    });
  });

  it('sends the aliases typed, lowercased and without a leading @', async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText('omnissiah');

    await user.type(screen.getByLabelText('Handle'), 'scout');
    await user.type(screen.getByLabelText('Aliases, optional'), 'Sc, @sct sc');
    await user.click(screen.getByRole('button', { name: 'Create agent' }));

    await waitFor(() => {
      expect(createAgent).toHaveBeenCalledWith({
        name: 'scout',
        aliases: ['sc', 'sct'],
      });
    });
  });

  it('shows the plan limit refusal in the server words', async () => {
    createAgent.mockRejectedValue(
      new ApiError({
        status: 403,
        statusText: 'Forbidden',
        body: {
          success: false,
          status: 403,
          message:
            'This workspace has reached its free plan limit of 2 agents. Remove one to make room.',
          request_id: 'req-1',
          error_code: 'PLAN_LIMIT_REACHED',
          details: { resource: 'agents', limit: 2, plan: 'free' },
        },
        url: '/api/workspaces/ws-1/agents',
        method: 'POST',
      })
    );
    const user = userEvent.setup();
    renderPage();
    await screen.findByText('omnissiah');

    await user.type(screen.getByLabelText('Handle'), 'scout');
    await user.click(screen.getByRole('button', { name: 'Create agent' }));

    expect(
      await screen.findByText(
        'This workspace has reached its free plan limit of 2 agents. Remove one to make room.'
      )
    ).toBeInTheDocument();
  });
});

describe('editing and deactivating', () => {
  it('sends only the fields that changed', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(
      await screen.findByRole('button', { name: 'Edit omnissiah' })
    );

    const dialog = screen.getByRole('dialog');
    const handle = within(dialog).getByLabelText('Handle');
    await user.clear(handle);
    await user.type(handle, 'renamed');
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));

    await waitFor(() => {
      expect(updateAgent).toHaveBeenCalledWith('agent-1', { name: 'renamed' });
    });
  });

  it('shows the aliases an agent answers to', async () => {
    listAgents.mockResolvedValue([agent({ aliases: ['omni', 'om'] })]);
    renderPage();

    expect(
      await screen.findByText('Also answers to @omni, @om')
    ).toBeInTheDocument();
  });

  it('sends the new alias set, and an empty one when they are cleared', async () => {
    listAgents.mockResolvedValue([agent({ aliases: ['om'] })]);
    const user = userEvent.setup();
    renderPage();
    await user.click(
      await screen.findByRole('button', { name: 'Edit omnissiah' })
    );

    const dialog = screen.getByRole('dialog');
    const aliases = within(dialog).getByLabelText('Aliases, optional');
    expect(aliases).toHaveValue('om');
    await user.clear(aliases);
    await user.type(aliases, 'om, omni');
    await user.click(within(dialog).getByRole('button', { name: 'Save' }));

    await waitFor(() => {
      expect(updateAgent).toHaveBeenCalledWith('agent-1', {
        aliases: ['om', 'omni'],
      });
    });

    await user.click(
      await screen.findByRole('button', { name: 'Edit omnissiah' })
    );
    const again = screen.getByRole('dialog');
    await user.clear(within(again).getByLabelText('Aliases, optional'));
    await user.click(within(again).getByRole('button', { name: 'Save' }));

    await waitFor(() => {
      expect(updateAgent).toHaveBeenLastCalledWith('agent-1', { aliases: [] });
    });
  });

  it('asks before deactivating and deactivates on confirm', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(
      await screen.findByRole('button', { name: 'Deactivate omnissiah' })
    );

    expect(deactivateAgent).not.toHaveBeenCalled();
    const dialog = screen.getByRole('dialog');
    await user.click(
      within(dialog).getByRole('button', { name: 'Deactivate agent' })
    );

    await waitFor(() => {
      expect(deactivateAgent).toHaveBeenCalledWith('agent-1');
    });
  });
});

describe("an agent's keys", () => {
  it('lists the keys without their secret, and mints one shown once', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(
      await screen.findByRole('button', {
        name: 'Manage settings for omnissiah',
      })
    );

    const keys = await screen.findByRole('list', {
      name: 'Keys for omnissiah',
    });
    expect(within(keys).getByText('Staging')).toBeInTheDocument();
    expect(screen.queryByText(/wpk_agent_plaintext/)).not.toBeInTheDocument();

    await user.type(screen.getByLabelText('Key name'), 'Prod');
    await user.click(screen.getByRole('button', { name: 'Mint key' }));

    await waitFor(() => {
      expect(createAgentApiKey).toHaveBeenCalledWith('agent-1', {
        name: 'Prod',
        scopes: ['issues:read'],
      });
    });
    expect(await screen.findByText('wpk_agent_plaintext')).toBeInTheDocument();
    expect(screen.getByText(/won't see it again/)).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Copy key' })
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByText('wpk_agent_plaintext')).not.toBeInTheDocument();
  });

  it('asks before revoking a key and revokes it on confirm', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(
      await screen.findByRole('button', {
        name: 'Manage settings for omnissiah',
      })
    );
    await user.click(await screen.findByRole('button', { name: 'Revoke' }));

    expect(revokeAgentApiKey).not.toHaveBeenCalled();
    const dialog = screen.getByRole('dialog');
    await user.click(
      within(dialog).getByRole('button', { name: 'Revoke key' })
    );

    await waitFor(() => {
      expect(revokeAgentApiKey).toHaveBeenCalledWith('agent-1', 'key-1');
    });
  });
});

describe("an agent's webhook", () => {
  /**
   * Opens the first agent's settings.
   *
   * @returns The user driving the page.
   */
  const openSettings = async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(
      await screen.findByRole('button', {
        name: 'Manage settings for omnissiah',
      })
    );
    return user;
  };

  it('sets one up and shows its secret once', async () => {
    saveAgentWebhook.mockResolvedValue(webhook({ secret: 'whsec_plaintext' }));
    const user = await openSettings();

    await user.type(
      await screen.findByLabelText('Webhook URL'),
      'https://agent.example.com/events'
    );
    await user.click(screen.getByRole('button', { name: 'Set up webhook' }));

    await waitFor(() => {
      expect(saveAgentWebhook).toHaveBeenCalledWith('agent-1', {
        url: 'https://agent.example.com/events',
      });
    });
    expect(await screen.findByText('whsec_plaintext')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Copy secret' })
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByText('whsec_plaintext')).not.toBeInTheDocument();
  });

  it('refuses a URL that is not https without calling the server', async () => {
    const user = await openSettings();

    await user.type(
      await screen.findByLabelText('Webhook URL'),
      'http://agent.example.com/events'
    );
    await user.click(screen.getByRole('button', { name: 'Set up webhook' }));

    expect(await screen.findByText('Enter an https URL.')).toBeInTheDocument();
    expect(saveAgentWebhook).not.toHaveBeenCalled();
  });

  it('shows an existing webhook by its hint, never its secret', async () => {
    getAgentWebhook.mockResolvedValue(webhook());
    await openSettings();

    expect(await screen.findByText('Secret ending abcd')).toBeInTheDocument();
    expect(screen.getByText('Enabled')).toBeInTheDocument();
    expect(screen.getByLabelText('Webhook URL')).toHaveValue(
      'https://agent.example.com/events'
    );
    expect(screen.queryByText(/whsec_/)).not.toBeInTheDocument();
  });

  it('rotates the secret and shows the new one once', async () => {
    getAgentWebhook.mockResolvedValue(webhook());
    const user = await openSettings();

    await user.click(
      await screen.findByRole('button', { name: 'Rotate secret' })
    );

    await waitFor(() => {
      expect(rotateAgentWebhookSecret).toHaveBeenCalledWith('agent-1');
    });
    expect(await screen.findByText('whsec_rotated')).toBeInTheDocument();
  });

  it('disables an enabled webhook', async () => {
    getAgentWebhook.mockResolvedValue(webhook());
    const user = await openSettings();

    await user.click(await screen.findByRole('button', { name: 'Disable' }));

    await waitFor(() => {
      expect(saveAgentWebhook).toHaveBeenCalledWith('agent-1', {
        enabled: false,
      });
    });
  });

  it('asks before deleting and deletes on confirm', async () => {
    getAgentWebhook.mockResolvedValue(webhook());
    const user = await openSettings();

    await user.click(
      await screen.findByRole('button', { name: 'Delete webhook' })
    );

    expect(deleteAgentWebhook).not.toHaveBeenCalled();
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Delete' }));

    await waitFor(() => {
      expect(deleteAgentWebhook).toHaveBeenCalledWith('agent-1');
    });
  });
});
