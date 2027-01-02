/**
 * The escalation policy routes: a team's policies, each a list of steps naming
 * whom to notify and how long to wait for an acknowledgement before the next.
 * Any team member keeps them.
 */

import apiClient, { type RequestOptions } from './client';
import { PolicyListReadSchema, PolicyReadSchema } from './schemas.generated';
import type {
  EscalationPolicyBody,
  EscalationPolicyListRead,
  EscalationPolicyRead,
} from '../types/Api';

/**
 * The route a team's escalation policies are listed on and added to.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @returns The path.
 */
export const escalationPoliciesPath = (
  workspaceId: string,
  teamId: string
): string => `/workspaces/${workspaceId}/teams/${teamId}/escalation-policies`;

/**
 * The route one escalation policy is patched and deleted on.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param policyId - The policy.
 * @returns The path.
 */
export const escalationPolicyPath = (
  workspaceId: string,
  teamId: string,
  policyId: string
): string => `${escalationPoliciesPath(workspaceId, teamId)}/${policyId}`;

/**
 * Lists a team's escalation policies, oldest first.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param signal - Aborts the read.
 * @returns The policies.
 */
export const listEscalationPolicies = async (
  workspaceId: string,
  teamId: string,
  signal?: AbortSignal
): Promise<EscalationPolicyListRead> => {
  const options: RequestOptions = signal === undefined ? {} : { signal };
  const response = await apiClient.get<EscalationPolicyListRead>(
    escalationPoliciesPath(workspaceId, teamId),
    { ...options, parse: PolicyListReadSchema }
  );
  return response.data;
};

/**
 * Creates an escalation policy.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param body - The policy's fields.
 * @returns The stored policy.
 */
export const createEscalationPolicy = async (
  workspaceId: string,
  teamId: string,
  body: EscalationPolicyBody
): Promise<EscalationPolicyRead> => {
  const response = await apiClient.post<EscalationPolicyRead>(
    escalationPoliciesPath(workspaceId, teamId),
    body,
    { parse: PolicyReadSchema }
  );
  return response.data;
};

/**
 * Changes an escalation policy; its steps are replaced whole.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param policyId - The policy.
 * @param body - The policy's fields.
 * @returns The stored policy.
 */
export const updateEscalationPolicy = async (
  workspaceId: string,
  teamId: string,
  policyId: string,
  body: EscalationPolicyBody
): Promise<EscalationPolicyRead> => {
  const response = await apiClient.patch<EscalationPolicyRead>(
    escalationPolicyPath(workspaceId, teamId, policyId),
    body,
    { parse: PolicyReadSchema }
  );
  return response.data;
};

/**
 * Deletes an escalation policy.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param policyId - The policy.
 */
export const deleteEscalationPolicy = async (
  workspaceId: string,
  teamId: string,
  policyId: string
): Promise<void> => {
  await apiClient.delete(escalationPolicyPath(workspaceId, teamId, policyId));
};
