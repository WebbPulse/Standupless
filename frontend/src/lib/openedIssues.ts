/**
 * Hands the list row of an issue being opened to the issue view, so the view
 * paints the row at once and reads the full issue in the background instead
 * of showing a skeleton for a round trip. A row is held only briefly: it is a
 * hand-off between the click and the view's first render, not a cache.
 */

import type { IssueRead } from '../types/Api';

/** How long a remembered row stays available to the view it opens. */
export const OPENED_ISSUE_TTL_MS = 30000;

/** How many rows are held at once, the latest kept. */
export const OPENED_ISSUE_LIMIT = 10;

/** A remembered row and when it was remembered. */
interface OpenedIssue {
  issue: IssueRead;
  at: number;
}

const opened = new Map<string, OpenedIssue>();

/**
 * The registry slot for one workspace and one ref.
 *
 * @param workspaceId - The workspace the issue belongs to.
 * @param ref - The issue's id or key.
 * @returns The slot's name.
 */
const slotOf = (workspaceId: string, ref: string): string =>
  JSON.stringify([workspaceId, ref]);

/**
 * Remembers `issue` as being opened, under both its id and its key, so a view
 * reading it either way finds it.
 *
 * @param workspaceId - The workspace the issue belongs to.
 * @param issue - The list row of the issue being opened.
 * @param now - The current time in epoch milliseconds.
 */
export const rememberOpenedIssue = (
  workspaceId: string,
  issue: IssueRead,
  now: number = Date.now()
): void => {
  if (workspaceId === '') return;
  const entry: OpenedIssue = { issue, at: now };
  for (const ref of [issue.id, issue.key]) {
    const slot = slotOf(workspaceId, ref);
    opened.delete(slot);
    opened.set(slot, entry);
  }
  while (opened.size > OPENED_ISSUE_LIMIT * 2) {
    const oldest = opened.keys().next();
    if (oldest.done === true) break;
    opened.delete(oldest.value);
  }
};

/**
 * The row remembered for `ref` in the last {@link OPENED_ISSUE_TTL_MS}.
 *
 * @param workspaceId - The workspace the issue belongs to.
 * @param ref - The issue's id or key, as the view reads it.
 * @param now - The current time in epoch milliseconds.
 * @returns The row, or undefined when none was opened recently.
 */
export const openedIssue = (
  workspaceId: string,
  ref: string,
  now: number = Date.now()
): IssueRead | undefined => {
  const entry = opened.get(slotOf(workspaceId, ref));
  if (entry === undefined || now - entry.at > OPENED_ISSUE_TTL_MS) {
    return undefined;
  }
  return entry.issue;
};

/** Drops every remembered row. */
export const forgetOpenedIssues = (): void => {
  opened.clear();
};
