/**
 * A workspace's agents and the keys that act as them. Every route here is a
 * workspace admin's, and the key routes refuse an API key caller outright, so
 * the settings page is the place an agent's first key is minted.
 */

import apiClient from './client';
import type {
  AgentApiKeyCreate,
  AgentCreate,
  AgentRead,
  AgentUpdate,
  ApiKeyCreatedRead,
  ApiKeyRead,
} from '../types/Api';

/**
 * The route a workspace's agents are listed and created on.
 *
 * @param workspaceId - The workspace's id.
 * @returns The route.
 */
export const agentsPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/agents`;

/**
 * The route one agent is read, changed and deactivated through.
 *
 * @param workspaceId - The workspace's id.
 * @param agentId - The agent's user id.
 * @returns The route.
 */
export const agentPath = (workspaceId: string, agentId: string): string =>
  `${agentsPath(workspaceId)}/${encodeURIComponent(agentId)}`;

/**
 * The route one agent's keys are listed and minted on.
 *
 * @param workspaceId - The workspace's id.
 * @param agentId - The agent's user id.
 * @returns The route.
 */
export const agentApiKeysPath = (
  workspaceId: string,
  agentId: string
): string => `${agentPath(workspaceId, agentId)}/api-keys`;

/**
 * Passes an abort signal through only when one was given.
 *
 * @param signal - The signal, if any.
 * @returns The request options carrying it, or none.
 */
const signalOptions = (
  signal?: AbortSignal
): { signal: AbortSignal } | undefined =>
  signal === undefined ? undefined : { signal };

/**
 * Lists the workspace's agents, oldest first, answering an empty list for a
 * malformed body.
 *
 * @param workspaceId - The workspace's id.
 * @param signal - Aborts the read.
 * @returns The agents.
 */
export const listAgents = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<AgentRead[]> => {
  const response = await apiClient.get<{ agents?: AgentRead[] }>(
    agentsPath(workspaceId),
    signalOptions(signal)
  );
  const body = response.data;
  return Array.isArray(body?.agents) ? body.agents : [];
};

/**
 * Creates an agent. The server refuses a handle a member already answers to,
 * and a workspace at its plan's agent limit.
 *
 * @param workspaceId - The workspace's id.
 * @param body - The agent's handle, name and description.
 * @returns The new agent.
 */
export const createAgent = async (
  workspaceId: string,
  body: AgentCreate
): Promise<AgentRead> => {
  const response = await apiClient.post<AgentRead>(
    agentsPath(workspaceId),
    body
  );
  return response.data;
};

/**
 * Changes an agent's handle, name or description.
 *
 * @param workspaceId - The workspace's id.
 * @param agentId - The agent's user id.
 * @param body - The fields to change.
 * @returns The agent after the change.
 */
export const updateAgent = async (
  workspaceId: string,
  agentId: string,
  body: AgentUpdate
): Promise<AgentRead> => {
  const response = await apiClient.patch<AgentRead>(
    agentPath(workspaceId, agentId),
    body
  );
  return response.data;
};

/**
 * Deactivates an agent: its keys are revoked and it leaves the workspace, while
 * the work it did keeps its name.
 *
 * @param workspaceId - The workspace's id.
 * @param agentId - The agent's user id.
 */
export const deactivateAgent = async (
  workspaceId: string,
  agentId: string
): Promise<void> => {
  await apiClient.delete<void>(agentPath(workspaceId, agentId));
};

/**
 * Lists the keys that act as one agent, newest first, revoked ones included.
 *
 * @param workspaceId - The workspace's id.
 * @param agentId - The agent's user id.
 * @param signal - Aborts the read.
 * @returns The keys, without any secret.
 */
export const listAgentApiKeys = async (
  workspaceId: string,
  agentId: string,
  signal?: AbortSignal
): Promise<ApiKeyRead[]> => {
  const response = await apiClient.get<{ api_keys?: ApiKeyRead[] }>(
    agentApiKeysPath(workspaceId, agentId),
    signalOptions(signal)
  );
  const body = response.data;
  return Array.isArray(body?.api_keys) ? body.api_keys : [];
};

/**
 * Mints a key that acts as the agent. This is the only response that ever
 * carries `secret`.
 *
 * @param workspaceId - The workspace's id.
 * @param agentId - The agent's user id.
 * @param body - The key's name, scopes, expiry and teams.
 * @returns The key with its secret.
 */
export const createAgentApiKey = async (
  workspaceId: string,
  agentId: string,
  body: AgentApiKeyCreate
): Promise<ApiKeyCreatedRead> => {
  const response = await apiClient.post<ApiKeyCreatedRead>(
    agentApiKeysPath(workspaceId, agentId),
    body
  );
  return response.data;
};

/**
 * Revokes one of the agent's keys.
 *
 * @param workspaceId - The workspace's id.
 * @param agentId - The agent's user id.
 * @param keyId - The key to revoke.
 */
export const revokeAgentApiKey = async (
  workspaceId: string,
  agentId: string,
  keyId: string
): Promise<void> => {
  await apiClient.delete<void>(
    `${agentApiKeysPath(workspaceId, agentId)}/${encodeURIComponent(keyId)}`
  );
};
