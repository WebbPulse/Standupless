import { describe, expect, it } from 'vitest';
import type { GithubIssueLinkRead, PullRequestUnlinkRead } from '../types/Api';
import { pullRequestReference, unlinkedMessage } from './pullRequestUnlink';

const link: GithubIssueLinkRead = {
  link_id: 'PR_node#iss-1',
  issue_id: 'iss-1',
  issue_key: 'ENG-1',
  repository_full_name: 'acme/api',
  pr_number: 7,
  pr_title: 'Boot',
  pr_url: 'https://github.com/acme/api/pull/7',
  pr_state: 'open',
  author_login: 'someone',
  closes_issue: false,
  applied_status_id: 'st-done',
  linked_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
};

/** An unlink answer with the given revert outcome. */
const result = (
  revert: PullRequestUnlinkRead['revert']
): PullRequestUnlinkRead => ({ link, revert, status_id: 'st-done' });

describe('pullRequestReference', () => {
  it('writes a GitHub pull request with # and a GitLab one with !', () => {
    expect(pullRequestReference(link)).toBe('acme/api#7');
    expect(pullRequestReference({ ...link, provider: 'gitlab' })).toBe(
      'acme/api!7'
    );
  });
});

describe('unlinkedMessage', () => {
  it('says only what was unlinked when no revert was asked for', () => {
    expect(unlinkedMessage('acme/api#7', result('not_requested'), false)).toBe(
      'Unlinked acme/api#7'
    );
  });

  it('says why a requested revert kept the status', () => {
    expect(
      unlinkedMessage('acme/api#7', result('status_changed_since'), true)
    ).toBe(
      'Unlinked acme/api#7. The status changed after it moved, so it was kept'
    );
    expect(
      unlinkedMessage('acme/api#7', result('prior_status_unknown'), true)
    ).toBe(
      'Unlinked acme/api#7. The earlier status is unknown, so it was kept'
    );
  });
});
