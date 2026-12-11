/**
 * The reads behind agent session cards and the delegate picker: an issue's
 * sessions, one session's activity, and the workspace's agent accounts. Each
 * polls through the shared polled query, quickly while a session is still
 * working and slowly once every session has finished, so a finished issue
 * costs no more than its comment thread does.
 */

import { useState } from 'react';
import {
  AgentActivityReadSchema,
  AgentSessionReadSchema,
} from '../api/schemas.generated';
import { useQueryAuth } from '@webbpulse/auth/react';
import { usePolledQuery } from '@webbpulse/api-client/react';
import {
  agentActivitiesKey,
  isTerminal,
  issueAgentSessionsKey,
  listAllAgentActivities,
  listIssueAgentSessions,
  listWorkspaceAgents,
  workspaceAgentsKey,
  type AgentActivity,
  type AgentSession,
  type WorkspaceAgent,
  WorkspaceAgentSchema,
} from '../api/agentSessions';

/** How often a working session is re-read. */
export const LIVE_POLL_MS = 4000;

/** How often an issue whose sessions have all finished is re-read for new ones. */
export const IDLE_POLL_MS = 20000;

/** How often a finished session's activity is re-read. */
export const FINISHED_POLL_MS = 120000;

/** How often the workspace's agent accounts are re-read. */
export const AGENTS_POLL_MS = 300000;

/** What a read hands its caller. */
export interface AgentRead<T> {
  data: T;
  error: unknown;
  isLoading: boolean;
}

/**
 * Reads an issue's agent sessions, quickly while any of them is working.
 *
 * @param workspaceId - The workspace.
 * @param issueId - The issue.
 * @param enabled - Whether to read at all.
 * @returns The sessions, oldest first.
 */
export const useIssueAgentSessions = (
  workspaceId: string,
  issueId: string,
  enabled: boolean
): AgentRead<AgentSession[]> => {
  const auth = useQueryAuth();
  const [live, setLive] = useState(false);
  const { data, error, isLoading } = usePolledQuery(
    ({ signal }) => listIssueAgentSessions(workspaceId, issueId, signal),
    {
      parse: AgentSessionReadSchema.array(),
      queryKey: issueAgentSessionsKey(issueId),
      auth,
      enabled,
      intervalMs: live ? LIVE_POLL_MS : IDLE_POLL_MS,
    }
  );
  const working = (data ?? []).some((session) => !isTerminal(session.state));
  if (working !== live) setLive(working);
  return { data: data ?? [], error, isLoading };
};

/**
 * Reads a session's whole activity stream, quickly while the session works.
 *
 * @param workspaceId - The workspace.
 * @param session - The session.
 * @returns The activity, oldest first.
 */
export const useAgentActivities = (
  workspaceId: string,
  session: AgentSession
): AgentRead<AgentActivity[]> => {
  const auth = useQueryAuth();
  const { data, error, isLoading } = usePolledQuery(
    ({ signal }) => listAllAgentActivities(workspaceId, session.id, signal),
    {
      parse: AgentActivityReadSchema.array(),
      queryKey: agentActivitiesKey(session.id),
      auth,
      intervalMs: isTerminal(session.state) ? FINISHED_POLL_MS : LIVE_POLL_MS,
    }
  );
  return { data: data ?? [], error, isLoading };
};

/**
 * Reads the workspace's agent accounts, suspended ones included.
 *
 * @param workspaceId - The workspace.
 * @param enabled - Whether to read at all.
 * @returns The agents.
 */
export const useWorkspaceAgents = (
  workspaceId: string,
  enabled = true
): AgentRead<WorkspaceAgent[]> => {
  const auth = useQueryAuth();
  const { data, error, isLoading } = usePolledQuery(
    ({ signal }) => listWorkspaceAgents(workspaceId, signal),
    {
      parse: WorkspaceAgentSchema.array(),
      queryKey: workspaceAgentsKey(workspaceId),
      auth,
      enabled: enabled && workspaceId !== '',
      intervalMs: AGENTS_POLL_MS,
    }
  );
  return { data: data ?? [], error, isLoading };
};
