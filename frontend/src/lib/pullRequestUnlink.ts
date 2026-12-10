/**
 * How an unlinked pull request is named and how the unlink's outcome reads,
 * shared by the issue page's unlink dialog and its linked pull request list.
 */

import type { GithubIssueLinkRead, PullRequestUnlinkRead } from '../types/Api';

/**
 * The pull request as people write it, with GitLab's `!` before a merge
 * request's number.
 *
 * @param link - The linked pull request.
 * @returns The reference, such as acme/api#7.
 */
export const pullRequestReference = (link: GithubIssueLinkRead): string =>
  `${link.repository_full_name}${link.provider === 'gitlab' ? '!' : '#'}${String(link.pr_number)}`;

/**
 * The toast an unlink ends with: what was removed and, when a revert was
 * asked for, what became of it.
 *
 * @param reference - The pull request as people write it.
 * @param result - The unlink route's answer.
 * @param reverting - Whether the revert was asked for.
 * @returns The toast text.
 */
export const unlinkedMessage = (
  reference: string,
  result: PullRequestUnlinkRead,
  reverting: boolean
): string => {
  if (!reverting) return `Unlinked ${reference}`;
  switch (result.revert) {
    case 'reverted':
      return `Unlinked ${reference} and moved the issue back`;
    case 'status_changed_since':
      return `Unlinked ${reference}. The status changed after it moved, so it was kept`;
    case 'prior_status_unknown':
      return `Unlinked ${reference}. The earlier status is unknown, so it was kept`;
    default:
      return `Unlinked ${reference}`;
  }
};
