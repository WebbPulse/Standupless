/**
 * A member's activity feed reads its next page as the list end nears view,
 * offers a retry when that page fails, and counts the entries loaded.
 */

import { fireEvent, render, screen } from '@testing-library/react';
import { waitForListEndTrigger } from '@webbpulse/api-client/testing';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { MemberActivity } from '../../hooks/useMemberActivity';
import type { ActivityContext } from '../../lib/activityDisplay';
import {
  installFakeIntersectionObserver,
  reachListEnd,
  scrollListEndIntoReach,
} from '../../test/intersection';
import type { MemberActivityRead } from '../../types/Api';
import MemberActivityFeed from './MemberActivityFeed';

vi.mock('../../hooks/useMemberActivityContext', () => ({
  memberAction: () => 'commented',
  useMemberActivityContext: (): ActivityContext => ({
    statuses: [],
    people: [],
    labels: [],
    issues: [],
    projects: [],
    cycles: [],
  }),
}));

/**
 * One comment row on the given issue.
 *
 * @param id - The row's id.
 * @returns The row.
 */
const row = (id: string): MemberActivityRead => ({
  id,
  type: 'comment',
  activity: null,
  comment: null,
  created_at: '2026-12-17T00:00:00Z',
  issue_id: `iss-${id}`,
  issue_key: `ENG-${id}`,
  issue_title: `Issue ${id}`,
  team_id: 'team-1',
});

/**
 * A loaded feed over a default with more to read.
 *
 * @param overrides - The fields to set.
 * @returns The feed.
 */
const feedOf = (overrides: Partial<MemberActivity>): MemberActivity => ({
  activity: [row('1'), row('2')],
  isLoading: false,
  error: null,
  isPaging: false,
  hasMore: true,
  loadMore: () => undefined,
  pageError: null,
  ...overrides,
});

/**
 * Renders the feed.
 *
 * @param feed - The read it draws.
 * @returns The render result.
 */
const renderFeed = (feed: MemberActivity) =>
  render(
    <MemoryRouter>
      <MemberActivityFeed
        feed={feed}
        workspaceId="ws-1"
        slug="mine"
        name="Grace"
      />
    </MemoryRouter>
  );

beforeEach(() => {
  installFakeIntersectionObserver();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('MemberActivityFeed', () => {
  it('reads the next page only once the list end nears view', async () => {
    const loadMore = vi.fn();
    renderFeed(feedOf({ loadMore }));

    await waitForListEndTrigger();
    expect(loadMore).not.toHaveBeenCalled();
    expect(screen.getByText('2+ entries')).toBeInTheDocument();
    await reachListEnd();
    expect(loadMore).toHaveBeenCalledTimes(1);
  });

  it('stops reading at the last page', () => {
    const loadMore = vi.fn();
    renderFeed(feedOf({ loadMore, hasMore: false }));

    scrollListEndIntoReach();
    expect(loadMore).not.toHaveBeenCalled();
    expect(screen.getByText('2 entries')).toBeInTheDocument();
  });

  it('offers a retry when the next page fails', () => {
    const loadMore = vi.fn();
    renderFeed(feedOf({ loadMore, pageError: new Error('Offline') }));

    scrollListEndIntoReach();
    expect(loadMore).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(loadMore).toHaveBeenCalledTimes(1);
  });
});
