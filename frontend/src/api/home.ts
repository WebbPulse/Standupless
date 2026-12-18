/**
 * The workspace home route: one aggregate read for the landing page, so the
 * page draws from one request rather than a fan of list reads.
 */

import apiClient from './client';
import type { HomeFocusRead, HomeRead } from '../types/Api';
import { HomeReadSchema } from './schemas.generated';

/** The home route, under the views prefix the gateway already routes. */
export const homePath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/views/home`;

const EMPTY_FOCUS: HomeFocusRead = {
  open_count: 0,
  truncated: false,
  attention_count: 0,
  in_progress_count: 0,
  up_next_count: 0,
  attention: [],
  in_progress: [],
  up_next: [],
};

const list = <T>(value: T[] | undefined | null): T[] =>
  Array.isArray(value) ? value : [];

/** Reads the caller's home, with `tz` deciding what today is for due dates. */
export const getHome = async (
  workspaceId: string,
  tz: string,
  signal?: AbortSignal
): Promise<HomeRead> => {
  const response = await apiClient.get<HomeRead>(homePath(workspaceId), {
    ...(signal === undefined ? { query: { tz } } : { query: { tz }, signal }),
    parse: HomeReadSchema,
  });
  const body = response.data;
  const focus = body?.focus ?? EMPTY_FOCUS;
  return {
    generated_at: body?.generated_at ?? '',
    today: body?.today ?? '',
    focus: {
      ...EMPTY_FOCUS,
      ...focus,
      attention: list(focus.attention),
      in_progress: list(focus.in_progress),
      up_next: list(focus.up_next),
    },
    inbox: {
      unread_count: body?.inbox?.unread_count ?? 0,
      items: list(body?.inbox?.items),
    },
    pull_requests: list(body?.pull_requests),
  };
};

export { browserTimezone } from '../lib/viewerTimezone';
