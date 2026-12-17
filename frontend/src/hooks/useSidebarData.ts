/**
 * Accessors for the sidebar's reads. Under the workspace layout each returns
 * the shared value, which outlives the page; anywhere else, such as a sidebar
 * rendered on its own in a test, each reads for itself.
 */

import { useContext } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import { usePolledQuery } from '@webbpulse/api-client/react';
import { getPulseCount } from '../api/pulse';
import { getReviews } from '../api/reviews';
import { getTriageSummary } from '../api/triage';
import {
  getInboxCounts,
  listViews,
  type SavedViewDisplayRead,
} from '../api/views';
import {
  SidebarDataContext,
  type SidebarDataContextType,
} from '../contexts/SidebarDataContextDefinition';
import {
  inboxCountsKey,
  pulseCountKey,
  reviewsKey,
  triageSummaryKey,
  viewsKey,
} from '../lib/queryKeys';
import type {
  InboxCountRead,
  ReviewsRead,
  TriageSummaryRead,
} from '../types/Api';
import { LOOKUP_POLL_MS } from '../lib/polling';
import {
  InboxCountReadSchema,
  ReviewsReadSchema,
  TriageSummaryReadSchema,
} from '../api/schemas.generated';
import { NumberSchema, ViewReadArraySchema } from '../api/derivedSchemas';

/** How often a fallback read repeats. */
const POLL_MS = 60000;

/** The shared reads when they belong to `workspaceId`, otherwise undefined. */
const useShared = (workspaceId: string): SidebarDataContextType | undefined => {
  const shared = useContext(SidebarDataContext);
  return shared !== undefined && shared.workspaceId === workspaceId
    ? shared
    : undefined;
};

/** Returns the triage count of every team with triage on in the workspace. */
export const useTriageSummary = (
  workspaceId: string
): TriageSummaryRead | null => {
  const shared = useShared(workspaceId);
  const auth = useQueryAuth();
  const own = usePolledQuery(
    ({ signal }) => getTriageSummary(workspaceId, signal),
    {
      parse: TriageSummaryReadSchema,
      intervalMs: POLL_MS,
      enabled: shared === undefined && workspaceId !== '',
      queryKey: triageSummaryKey(workspaceId),
      auth,
    }
  );
  return shared === undefined ? own.data : shared.triage;
};

/**
 * Returns every saved view the caller can open in the workspace, each marked
 * with whether they starred it, so the sidebar can list their favorites.
 */
export const useOwnViews = (
  workspaceId: string
): SavedViewDisplayRead[] | null => {
  const shared = useShared(workspaceId);
  const auth = useQueryAuth();
  const own = usePolledQuery(
    (context) => listViews(workspaceId, { scope: 'all' }, context),
    {
      parse: ViewReadArraySchema,
      intervalMs: LOOKUP_POLL_MS,
      enabled: shared === undefined && workspaceId !== '',
      queryKey: viewsKey(workspaceId, 'all', ''),
      auth,
    }
  );
  return shared === undefined ? own.data : shared.views;
};

/**
 * Returns every unread count of the caller in the workspace: the total, each
 * tab of the split inbox and the badge. The sidebar badge and the inbox tabs
 * read this one entry, so the endpoint is polled once for both.
 */
export const useInboxCounts = (workspaceId: string): InboxCountRead | null => {
  const shared = useShared(workspaceId);
  const auth = useQueryAuth();
  const own = usePolledQuery(
    ({ signal }) => getInboxCounts(workspaceId, signal),
    {
      parse: InboxCountReadSchema,
      intervalMs: POLL_MS,
      enabled: shared === undefined && workspaceId !== '',
      queryKey: inboxCountsKey(workspaceId),
      auth,
    }
  );
  return shared === undefined ? own.data : shared.inboxCounts;
};

/**
 * Returns the caller's unread badge count in the workspace, which keeps to the
 * Priority tab while the split inbox is on.
 */
export const useInboxCount = (workspaceId: string): number | null => {
  const counts = useInboxCounts(workspaceId);
  return counts === null ? null : (counts.badge ?? counts.unread);
};

/**
 * Returns the caller's Reviews list in the workspace. The page and the sidebar
 * badge share one read, so opening Reviews shows the badge's last answer at once.
 */
export const useReviews = (workspaceId: string): ReviewsRead | null => {
  const shared = useShared(workspaceId);
  const auth = useQueryAuth();
  const own = usePolledQuery(({ signal }) => getReviews(workspaceId, signal), {
    parse: ReviewsReadSchema,
    intervalMs: POLL_MS,
    enabled: shared === undefined && workspaceId !== '',
    queryKey: reviewsKey(workspaceId),
    auth,
  });
  return shared === undefined ? own.data : shared.reviews;
};

/** Returns the caller's unread Pulse count in the workspace. */
export const usePulseCount = (workspaceId: string): number | null => {
  const shared = useShared(workspaceId);
  const auth = useQueryAuth();
  const own = usePolledQuery(
    ({ signal }) => getPulseCount(workspaceId, signal),
    {
      parse: NumberSchema,
      intervalMs: POLL_MS,
      enabled: shared === undefined && workspaceId !== '',
      queryKey: pulseCountKey(workspaceId),
      auth,
    }
  );
  return shared === undefined ? own.data : shared.pulseCount;
};
