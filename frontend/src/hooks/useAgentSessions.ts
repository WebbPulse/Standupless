/**
 * The reads behind agent session cards and the delegate picker: an issue's
 * sessions, one session's activity, and the workspace's agent accounts. Each
 * polls through the shared polled query, quickly while a session is still
 * working and slowly once every session has finished, so a finished issue
 * costs no more than its comment thread does. A session's activity polls only
 * its newest page and loads earlier pages when asked.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { z } from 'zod';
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
  listIssueAgentSessions,
  listNewestAgentActivities,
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

/** What the activity read hands a session card. */
export interface AgentActivitiesRead extends AgentRead<AgentActivity[]> {
  /** Whether activity older than what is loaded exists. */
  hasEarlier: boolean;
  /** True while an earlier page is being read. */
  isLoadingEarlier: boolean;
  /** Reads the page before the oldest activity loaded. */
  loadEarlier: () => void;
}

/** The pages a card loaded beyond the newest one, newest first. */
export interface EarlierActivity {
  sessionId: string;
  rows: AgentActivity[];
  nextCursor: string | null;
}

/** The newest page before the first read lands, held once so its identity is stable. */
const NO_ACTIVITY: AgentActivity[] = [];

const NewestPageSchema = z.object({
  items: AgentActivityReadSchema.array(),
  next_cursor: z.string().nullable(),
});

/**
 * Drops repeated activities, keeping the first copy of each.
 *
 * @param rows - Activities, newest first.
 * @returns The activities without repeats, in the same order.
 */
const uniqueById = (rows: AgentActivity[]): AgentActivity[] => {
  const seen = new Set<string>();
  return rows.filter((row) => {
    if (seen.has(row.id)) return false;
    seen.add(row.id);
    return true;
  });
};

/**
 * Keeps the activities a new poll pushed out of the newest page, so they stay
 * between that page and the earlier pages already loaded. An ephemeral one is
 * let go, because once anything follows it the server no longer lists it.
 *
 * @param earlier - The earlier pages held.
 * @param previous - The newest page before the poll, newest first.
 * @param next - The newest page the poll answered, newest first.
 * @returns The earlier pages with the pushed-out activities on top.
 */
export const carryPushedOut = (
  earlier: EarlierActivity,
  previous: AgentActivity[],
  next: AgentActivity[]
): EarlierActivity => {
  const kept = new Set(next.map((row) => row.id));
  const pushed = previous.filter((row) => !kept.has(row.id) && !row.ephemeral);
  if (pushed.length === 0) return earlier;
  return { ...earlier, rows: uniqueById([...pushed, ...earlier.rows]) };
};

/**
 * Joins the newest page and the earlier pages into the stream a card draws.
 *
 * @param newest - The newest page, newest first.
 * @param earlier - The earlier pages, newest first.
 * @returns Every loaded activity once, oldest first.
 */
export const joinActivity = (
  newest: AgentActivity[],
  earlier: AgentActivity[]
): AgentActivity[] => uniqueById([...newest, ...earlier]).reverse();

/**
 * Reads a session's newest activity on a poll, quickly while the session
 * works, and its earlier activity a page at a time on request.
 *
 * @param workspaceId - The workspace.
 * @param session - The session.
 * @returns The loaded activity, oldest first, and the control for earlier pages.
 */
export const useAgentActivities = (
  workspaceId: string,
  session: AgentSession
): AgentActivitiesRead => {
  const auth = useQueryAuth();
  const sessionId = session.id;
  const { data, error, isLoading } = usePolledQuery(
    ({ signal }) =>
      listNewestAgentActivities(workspaceId, sessionId, undefined, signal),
    {
      parse: NewestPageSchema,
      queryKey: agentActivitiesKey(sessionId),
      auth,
      intervalMs: isTerminal(session.state) ? FINISHED_POLL_MS : LIVE_POLL_MS,
    }
  );
  const newest: AgentActivity[] = data?.items ?? NO_ACTIVITY;

  const [stored, setStored] = useState<EarlierActivity | null>(null);
  const [seen, setSeen] = useState(newest);
  const [isLoadingEarlier, setIsLoadingEarlier] = useState(false);
  const earlier = stored?.sessionId === sessionId ? stored : null;
  if (seen !== newest) {
    setSeen(newest);
    if (earlier !== null) setStored(carryPushedOut(earlier, seen, newest));
  }

  const sessionRef = useRef(sessionId);
  useEffect(() => {
    sessionRef.current = sessionId;
  }, [sessionId]);

  const cursor =
    earlier === null ? (data?.next_cursor ?? null) : earlier.nextCursor;
  const loadEarlier = useCallback(() => {
    if (cursor === null || isLoadingEarlier) return;
    const startedOn = sessionId;
    const lasting = newest.filter((row) => !row.ephemeral);
    setIsLoadingEarlier(true);
    listNewestAgentActivities(workspaceId, sessionId, cursor)
      .then((page) => {
        if (sessionRef.current !== startedOn) return;
        setStored((held) => ({
          sessionId: startedOn,
          rows: uniqueById(
            held?.sessionId === startedOn
              ? [...held.rows, ...page.items]
              : [...lasting, ...page.items]
          ),
          nextCursor: page.next_cursor,
        }));
      })
      .catch(() => undefined)
      .finally(() => {
        setIsLoadingEarlier(false);
      });
  }, [workspaceId, sessionId, cursor, isLoadingEarlier, newest]);

  return {
    data: joinActivity(newest, earlier?.rows ?? []),
    error,
    isLoading,
    hasEarlier: cursor !== null,
    isLoadingEarlier,
    loadEarlier,
  };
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
