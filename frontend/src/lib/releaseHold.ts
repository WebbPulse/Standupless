/**
 * An issue's release hold: a release shipped every pull request linked to the
 * issue, but they only said `Refs`, so the issue stayed open.
 */

import type { IssueRead } from '../types/Api';
import { fullTimestamp } from './relativeTime';

/** The issue fields a release hold reads. */
export type ReleaseHoldFields = Pick<
  IssueRead,
  'release_held_at' | 'release_held_by'
>;

/**
 * Whether a release shipped all of the issue's linked work and left it open.
 *
 * @param issue - The issue's release hold fields.
 * @returns True while the hold stands.
 */
export const isReleaseHeld = (issue: ReleaseHoldFields): boolean =>
  typeof issue.release_held_at === 'string';

/**
 * The sentence that says which release shipped the work, and what to do next.
 *
 * @param issue - The issue's release hold fields.
 * @returns The explanation, or null with no hold.
 */
export const releaseHoldTitle = (issue: ReleaseHoldFields): string | null => {
  if (typeof issue.release_held_at !== 'string') return null;
  const release =
    typeof issue.release_held_by === 'string'
      ? ` in ${issue.release_held_by}`
      : '';
  return `Every linked pull request was released${release} on ${fullTimestamp(issue.release_held_at)}. A pull request says Refs, so the issue stayed open: close it, or move it to the work that remains.`;
};
