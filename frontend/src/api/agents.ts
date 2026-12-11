/**
 * A workspace's agents and the keys that act as them. Every route here is a
 * workspace admin's, and the key routes refuse an API key caller outright, so
 * the settings page is the place an agent's first key is minted.
 */

import apiClient, { isApiErrorWithStatus } from './client';
import type {
  AgentApiKeyCreate,
  AgentCreate,
  AgentRead,
  AgentUpdate,
  ApiKeyCreatedRead,
  ApiKeyRead,
  AgentWebhookRead,
  AgentWebhookWrite,
} from '../types/Api';
import {
  AgentListReadSchema,
  AgentReadSchema,
  ApiKeyCreatedSchema,
  ApiKeyListReadSchema,
  AgentWebhookReadSchema,
} from './schemas.generated';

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
 * The route one agent's webhook is read, set up, changed and deleted through.
 *
 * @param workspaceId - The workspace's id.
 * @param agentId - The agent's user id.
 * @returns The route.
 */
export const agentWebhookPath = (
  workspaceId: string,
  agentId: string
): string => `${agentPath(workspaceId, agentId)}/webhook`;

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
    { ...signalOptions(signal), parse: AgentListReadSchema }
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
    body,
    { parse: AgentReadSchema }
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
    body,
    { parse: AgentReadSchema }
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
  await apiClient.delete(agentPath(workspaceId, agentId));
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
    { ...signalOptions(signal), parse: ApiKeyListReadSchema }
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
    body,
    { parse: ApiKeyCreatedSchema }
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
  await apiClient.delete(
    `${agentApiKeysPath(workspaceId, agentId)}/${encodeURIComponent(keyId)}`
  );
};

/**
 * Reads an agent's webhook, answering `null` when it has none. The secret is
 * never in this answer.
 *
 * @param workspaceId - The workspace's id.
 * @param agentId - The agent's user id.
 * @param signal - Aborts the read.
 * @returns The webhook, or `null`.
 * @throws The API error for anything but a missing webhook.
 */
export const getAgentWebhook = async (
  workspaceId: string,
  agentId: string,
  signal?: AbortSignal
): Promise<AgentWebhookRead | null> => {
  try {
    const response = await apiClient.get<AgentWebhookRead>(
      agentWebhookPath(workspaceId, agentId),
      { ...signalOptions(signal), parse: AgentWebhookReadSchema }
    );
    return response.data ?? null;
  } catch (error) {
    if (isApiErrorWithStatus(error) && error.status === 404) return null;
    throw error;
  }
};

/**
 * Sets up an agent's webhook, or changes its URL or whether it is enabled. Set
 * up is the one change that answers with `secret`.
 *
 * @param workspaceId - The workspace's id.
 * @param agentId - The agent's user id.
 * @param body - The URL and enabled flag to set.
 * @returns The webhook after the change.
 */
export const saveAgentWebhook = async (
  workspaceId: string,
  agentId: string,
  body: AgentWebhookWrite
): Promise<AgentWebhookRead> => {
  const response = await apiClient.put<AgentWebhookRead>(
    agentWebhookPath(workspaceId, agentId),
    body,
    { parse: AgentWebhookReadSchema }
  );
  return response.data;
};

/**
 * Rotates an agent's webhook secret. The old secret stops signing at once.
 *
 * @param workspaceId - The workspace's id.
 * @param agentId - The agent's user id.
 * @returns The webhook with its new secret.
 */
export const rotateAgentWebhookSecret = async (
  workspaceId: string,
  agentId: string
): Promise<AgentWebhookRead> => {
  const response = await apiClient.post<AgentWebhookRead>(
    `${agentWebhookPath(workspaceId, agentId)}/rotate`,
    undefined,
    { parse: AgentWebhookReadSchema }
  );
  return response.data;
};

/**
 * Deletes an agent's webhook, so its session events go nowhere.
 *
 * @param workspaceId - The workspace's id.
 * @param agentId - The agent's user id.
 */
export const deleteAgentWebhook = async (
  workspaceId: string,
  agentId: string
): Promise<void> => {
  await apiClient.delete(agentWebhookPath(workspaceId, agentId));
};
