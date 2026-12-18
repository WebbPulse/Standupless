/**
 * Agent sessions on an issue, as Linear's agent sessions are: one run of an
 * agent, its plan, the links it offers and the stream of activity it writes. A
 * person only ever posts a prompt into a session, optionally carrying the stop
 * signal. Every body is read as unknown and narrowed field by field, so a
 * malformed row is dropped rather than drawn half filled.
 *
 * The workspace's agent accounts are read here too, for the names a session
 * card shows and for the delegate picker.
 */

import type { QueryKey } from '@webbpulse/api-client/react';
import { z } from 'zod';
import apiClient from './client';

/** Where a session is in its life, Linear's `AgentSessionState`. */
export type AgentSessionState =
  'pending' | 'active' | 'awaiting_input' | 'error' | 'complete';

/** Where one plan step stands. */
export type PlanStepStatus =
  'pending' | 'in_progress' | 'completed' | 'canceled';

/** One step of the plan an agent shows for its session. */
export interface PlanStep {
  content: string;
  status: PlanStepStatus;
}

/** A link the agent offers out of its session. */
export interface ExternalUrl {
  label: string;
  url: string;
}

/** One agent session as the routes return it. */
export interface AgentSession {
  id: string;
  workspace_id: string;
  issue_id: string;
  agent_id: string;
  creator_id: string;
  source_comment_id: string | null;
  state: AgentSessionState;
  plan: PlanStep[];
  external_urls: ExternalUrl[];
  created_at: string;
  updated_at: string;
  started_at: string | null;
  ended_at: string | null;
}

/** What kind of thing one activity says. */
export type AgentActivityType =
  'thought' | 'action' | 'elicitation' | 'response' | 'error' | 'prompt';

/** The signal an activity may carry. */
export type AgentActivitySignal = 'stop' | 'auth' | 'select' | 'continue';

/** Who wrote an activity: the agent's app or a person. */
export type AgentActorKind = 'app' | 'user';

/** What one activity says. */
export interface AgentActivityContent {
  type: AgentActivityType;
  body: string | null;
  action: string | null;
  parameter: string | null;
  result: string | null;
}

/** One session activity as the routes return it. */
export interface AgentActivity {
  id: string;
  session_id: string;
  issue_id: string;
  author_id: string;
  actor_kind: AgentActorKind;
  content: AgentActivityContent;
  signal: AgentActivitySignal | null;
  ephemeral: boolean;
  source_comment_id: string | null;
  created_at: string;
}

/** One page of a session's activity, oldest first. */
export interface AgentActivityPage {
  items: AgentActivity[];
  next_cursor: string | null;
}

/** Whether an agent account may act. */
export type AgentStatus = 'active' | 'suspended';

/** One agent account of the workspace. */
export interface WorkspaceAgent {
  id: string;
  name: string;
  full_name: string;
  avatar_url: string | null;
  status: AgentStatus;
}

/** Checks a {@link WorkspaceAgent} as the polled cache hands it back. */
export const WorkspaceAgentSchema = z.object({
  id: z.string(),
  name: z.string(),
  full_name: z.string(),
  avatar_url: z.string().nullable(),
  status: z.enum(['active', 'suspended']),
});

/** The states a session leaves only by being prompted again. */
export const TERMINAL_STATES: ReadonlySet<AgentSessionState> = new Set([
  'error',
  'complete',
]);

/** Whether a session has stopped working. */
export const isTerminal = (state: AgentSessionState): boolean =>
  TERMINAL_STATES.has(state);

/** The cache key one issue's sessions are held under. */
export const issueAgentSessionsKey = (issueId: string): QueryKey => [
  'agent-sessions',
  issueId,
];

/** The cache key one session's activity is held under. */
export const agentActivitiesKey = (sessionId: string): QueryKey => [
  'agent-activities',
  sessionId,
];

/** The cache key the workspace's agent accounts are held under. */
export const workspaceAgentsKey = (workspaceId: string): QueryKey => [
  'workspace-agents',
  workspaceId,
];

/** The route one issue's sessions are listed on. */
export const issueAgentSessionsPath = (
  workspaceId: string,
  issueId: string
): string => `/workspaces/${workspaceId}/issues/${issueId}/agent-sessions`;

/** The route one session's activity is listed and posted on. */
export const agentActivitiesPath = (
  workspaceId: string,
  sessionId: string
): string =>
  `/workspaces/${workspaceId}/agent-sessions/${sessionId}/activities`;

/** The route the workspace's agent accounts are listed on. */
export const workspaceAgentsPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/agents`;

/** A parsed JSON object, keyed by field name. */
type JsonObject = Record<string, unknown>;

/**
 * Whether a value is a JSON object.
 *
 * @param value - The value to test.
 * @returns True for a non-null, non-array object.
 */
const isObject = (value: unknown): value is JsonObject =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

/**
 * Reads a field as a string, or null when it is anything else.
 *
 * @param body - The object to read.
 * @param field - The field name.
 * @returns The string, or null.
 */
const text = (body: JsonObject, field: string): string | null => {
  const value = body[field];
  return typeof value === 'string' ? value : null;
};

/**
 * Narrows a value to one of a fixed set of strings.
 *
 * @param allowed - The strings accepted.
 * @param value - The value to narrow.
 * @returns The value when it is one of `allowed`, otherwise null.
 */
const oneOf = <T extends string>(
  allowed: readonly T[],
  value: unknown
): T | null => allowed.find((option) => option === value) ?? null;

/**
 * Reads a field as an array, or an empty one when it is anything else.
 *
 * @param body - The object to read.
 * @param field - The field name.
 * @returns The array's items.
 */
const items = (body: unknown, field: string): unknown[] => {
  if (!isObject(body)) return [];
  const value = body[field];
  return Array.isArray(value) ? value : [];
};

/**
 * Keeps the values a parser accepts.
 *
 * @param values - The raw values.
 * @param parse - Answers the parsed value, or null to drop it.
 * @returns The parsed values, in order.
 */
const parseAll = <T>(
  values: unknown[],
  parse: (value: unknown) => T | null
): T[] =>
  values.flatMap((value) => {
    const parsed = parse(value);
    return parsed === null ? [] : [parsed];
  });

const SESSION_STATES = [
  'pending',
  'active',
  'awaiting_input',
  'error',
  'complete',
] as const satisfies readonly AgentSessionState[];

const STEP_STATUSES = [
  'pending',
  'in_progress',
  'completed',
  'canceled',
] as const satisfies readonly PlanStepStatus[];

const ACTIVITY_TYPES = [
  'thought',
  'action',
  'elicitation',
  'response',
  'error',
  'prompt',
] as const satisfies readonly AgentActivityType[];

const SIGNALS = [
  'stop',
  'auth',
  'select',
  'continue',
] as const satisfies readonly AgentActivitySignal[];

const ACTOR_KINDS = [
  'app',
  'user',
] as const satisfies readonly AgentActorKind[];

/**
 * Parses one plan step.
 *
 * @param value - The raw step.
 * @returns The step, or null when it is malformed.
 */
const parsePlanStep = (value: unknown): PlanStep | null => {
  if (!isObject(value)) return null;
  const content = text(value, 'content');
  const status = oneOf(STEP_STATUSES, value['status']);
  return content === null || status === null ? null : { content, status };
};

/**
 * Parses one external link.
 *
 * @param value - The raw link.
 * @returns The link, or null when it is malformed.
 */
const parseExternalUrl = (value: unknown): ExternalUrl | null => {
  if (!isObject(value)) return null;
  const label = text(value, 'label');
  const url = text(value, 'url');
  return label === null || url === null ? null : { label, url };
};

/**
 * Parses one session.
 *
 * @param value - The raw session.
 * @returns The session, or null when a required field is missing or malformed.
 */
export const parseAgentSession = (value: unknown): AgentSession | null => {
  if (!isObject(value)) return null;
  const id = text(value, 'id');
  const workspaceId = text(value, 'workspace_id');
  const issueId = text(value, 'issue_id');
  const agentId = text(value, 'agent_id');
  const creatorId = text(value, 'creator_id');
  const state = oneOf(SESSION_STATES, value['state']);
  const createdAt = text(value, 'created_at');
  const updatedAt = text(value, 'updated_at');
  if (
    id === null ||
    workspaceId === null ||
    issueId === null ||
    agentId === null ||
    creatorId === null ||
    state === null ||
    createdAt === null ||
    updatedAt === null
  ) {
    return null;
  }
  return {
    id,
    workspace_id: workspaceId,
    issue_id: issueId,
    agent_id: agentId,
    creator_id: creatorId,
    source_comment_id: text(value, 'source_comment_id'),
    state,
    plan: parseAll(items(value, 'plan'), parsePlanStep),
    external_urls: parseAll(items(value, 'external_urls'), parseExternalUrl),
    created_at: createdAt,
    updated_at: updatedAt,
    started_at: text(value, 'started_at'),
    ended_at: text(value, 'ended_at'),
  };
};

/**
 * Parses one activity.
 *
 * @param value - The raw activity.
 * @returns The activity, or null when a required field is missing or malformed.
 */
export const parseAgentActivity = (value: unknown): AgentActivity | null => {
  if (!isObject(value)) return null;
  const content = value['content'];
  if (!isObject(content)) return null;
  const id = text(value, 'id');
  const sessionId = text(value, 'session_id');
  const issueId = text(value, 'issue_id');
  const authorId = text(value, 'author_id');
  const actorKind = oneOf(ACTOR_KINDS, value['actor_kind']);
  const type = oneOf(ACTIVITY_TYPES, content['type']);
  const createdAt = text(value, 'created_at');
  if (
    id === null ||
    sessionId === null ||
    issueId === null ||
    authorId === null ||
    actorKind === null ||
    type === null ||
    createdAt === null
  ) {
    return null;
  }
  return {
    id,
    session_id: sessionId,
    issue_id: issueId,
    author_id: authorId,
    actor_kind: actorKind,
    content: {
      type,
      body: text(content, 'body'),
      action: text(content, 'action'),
      parameter: text(content, 'parameter'),
      result: text(content, 'result'),
    },
    signal: oneOf(SIGNALS, value['signal']),
    ephemeral: value['ephemeral'] === true,
    source_comment_id: text(value, 'source_comment_id'),
    created_at: createdAt,
  };
};

/**
 * Parses one agent account.
 *
 * @param value - The raw agent.
 * @returns The agent, or null when its id or name is missing.
 */
export const parseWorkspaceAgent = (value: unknown): WorkspaceAgent | null => {
  if (!isObject(value)) return null;
  const id = text(value, 'id');
  const name = text(value, 'name');
  if (id === null || name === null) return null;
  return {
    id,
    name,
    full_name: text(value, 'full_name') ?? '',
    avatar_url: text(value, 'avatar_url'),
    status:
      oneOf(['active', 'suspended'] as const, value['status']) ?? 'active',
  };
};

/**
 * Passes an abort signal through only when one was given.
 *
 * @param signal - The signal, if any.
 * @returns Request options carrying it, or undefined.
 */
const signalOptions = (
  signal?: AbortSignal
): { signal: AbortSignal } | undefined =>
  signal === undefined ? undefined : { signal };

/**
 * Lists one issue's agent sessions, oldest first.
 *
 * @param workspaceId - The workspace.
 * @param issueId - The issue.
 * @param signal - Aborts the read.
 * @returns The sessions that parsed.
 */
export const listIssueAgentSessions = async (
  workspaceId: string,
  issueId: string,
  signal?: AbortSignal
): Promise<AgentSession[]> => {
  const response = await apiClient.get(
    issueAgentSessionsPath(workspaceId, issueId),
    signalOptions(signal)
  );
  return parseAll(items(response.data, 'items'), parseAgentSession).sort(
    (left, right) => left.created_at.localeCompare(right.created_at)
  );
};

/**
 * Reads one page of a session's activity, oldest first.
 *
 * @param workspaceId - The workspace.
 * @param sessionId - The session.
 * @param params - The cursor to continue from and the page size.
 * @param signal - Aborts the read.
 * @returns The page.
 */
export const listAgentActivities = async (
  workspaceId: string,
  sessionId: string,
  params: { cursor?: string; limit?: number } = {},
  signal?: AbortSignal
): Promise<AgentActivityPage> => {
  const response = await apiClient.get(
    agentActivitiesPath(workspaceId, sessionId),
    { query: params, ...signalOptions(signal) }
  );
  const body = response.data;
  return {
    items: parseAll(items(body, 'items'), parseAgentActivity),
    next_cursor: isObject(body) ? text(body, 'next_cursor') : null,
  };
};

/** How many activities one page asks for while reading a session to the end. */
export const ACTIVITY_PAGE_SIZE = 100;

/** The most pages one read follows, so a runaway cursor cannot loop forever. */
export const MAX_ACTIVITY_PAGES = 20;

/**
 * Reads a session's whole activity stream, following the cursor.
 *
 * @param workspaceId - The workspace.
 * @param sessionId - The session.
 * @param signal - Aborts the read.
 * @returns Every activity, oldest first.
 */
export const listAllAgentActivities = async (
  workspaceId: string,
  sessionId: string,
  signal?: AbortSignal
): Promise<AgentActivity[]> => {
  const out: AgentActivity[] = [];
  let cursor: string | undefined;
  // eslint-disable-next-line webbpulse-perf/no-full-drain -- completeness-critical: a session transcript reads oldest first and is wrong with rows missing, capped at MAX_ACTIVITY_PAGES (PLAT-758)
  for (let page = 0; page < MAX_ACTIVITY_PAGES; page += 1) {
    const read = await listAgentActivities(
      workspaceId,
      sessionId,
      {
        limit: ACTIVITY_PAGE_SIZE,
        ...(cursor === undefined ? {} : { cursor }),
      },
      signal
    );
    out.push(...read.items);
    if (read.next_cursor === null) break;
    cursor = read.next_cursor;
  }
  return out;
};

/**
 * Posts a prompt into a session, the only activity a person may write.
 *
 * @param workspaceId - The workspace.
 * @param sessionId - The session.
 * @param body - What the person says.
 * @param signal - `stop` to ask the agent to stop, or none.
 * @returns The activity the server recorded, or null when its body did not parse.
 */
export const postAgentPrompt = async (
  workspaceId: string,
  sessionId: string,
  body: string,
  signal: 'stop' | null = null
): Promise<AgentActivity | null> => {
  const response = await apiClient.post(
    agentActivitiesPath(workspaceId, sessionId),
    {
      content: { type: 'prompt', body },
      ...(signal === null ? {} : { signal }),
    }
  );
  return parseAgentActivity(response.data);
};

/**
 * Lists the workspace's agent accounts, suspended ones included.
 *
 * @param workspaceId - The workspace.
 * @param signal - Aborts the read.
 * @returns The agents that parsed.
 */
export const listWorkspaceAgents = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<WorkspaceAgent[]> => {
  const response = await apiClient.get(
    workspaceAgentsPath(workspaceId),
    signalOptions(signal)
  );
  return parseAll(items(response.data, 'agents'), parseWorkspaceAgent);
};
