/**
 * The home's pure shape: each attention issue sits under its most urgent
 * reason only, and section jumps land on the first row of the next or
 * previous section without running off either end, only review requests
 * still waiting on the caller show, and the teams whose
 * lists the rows need are known from the team list before the home read.
 */

import { describe, expect, it } from 'vitest';
import type {
  HomeFocusRead,
  IssueRead,
  ReviewGroup,
  ReviewItemRead,
  ReviewsRead,
  TeamRead,
} from '../../../types/Api';
import {
  REVIEW_LIMIT,
  contextTeamIds,
  focusGroups,
  greetingFor,
  jumpSection,
  reviewRequests,
  type HomeNavItem,
} from './homeModel';

const issue = (id: string): IssueRead => ({ id }) as IssueRead;

const focus = (overrides: Partial<HomeFocusRead>): HomeFocusRead => ({
  open_count: 0,
  truncated: false,
  attention_count: 0,
  in_progress_count: 0,
  up_next_count: 0,
  attention: [],
  in_progress: [],
  up_next: [],
  ...overrides,
});

describe('focusGroups', () => {
  it('files each attention issue under its most urgent reason, then the rest', () => {
    const groups = focusGroups(
      focus({
        attention: [
          { issue: issue('a'), reasons: ['due_soon', 'sla_breached'] },
          { issue: issue('b'), reasons: ['blocked'] },
          { issue: issue('c'), reasons: ['overdue'] },
        ],
        in_progress: [issue('d')],
        in_progress_count: 4,
      })
    );

    expect(groups.map((group) => group.id)).toEqual([
      'overdue',
      'sla_breached',
      'blocked',
      'in_progress',
    ]);
    expect(groups[1]?.issues.map((row) => row.id)).toEqual(['a']);
    expect(groups[3]?.total).toBe(4);
  });

  it('is empty when nothing is assigned', () => {
    expect(focusGroups(focus({}))).toEqual([]);
  });
});

describe('jumpSection', () => {
  const items: HomeNavItem[] = [
    { section: 'focus', id: '1' },
    { section: 'focus', id: '2' },
    { section: 'reviews', id: '3' },
    { section: 'inbox', id: '4' },
    { section: 'inbox', id: '5' },
  ];

  it('moves to the first row of the next and previous section', () => {
    expect(jumpSection(items, 1, 1)).toBe(2);
    expect(jumpSection(items, 2, 1)).toBe(3);
    expect(jumpSection(items, 4, -1)).toBe(2);
  });

  it('stays on the last section going forward and the first going back', () => {
    expect(jumpSection(items, 4, 1)).toBe(3);
    expect(jumpSection(items, 0, -1)).toBe(0);
  });

  it('starts at either end from nothing highlighted', () => {
    expect(jumpSection(items, -1, 1)).toBe(0);
    expect(jumpSection(items, -1, -1)).toBe(3);
    expect(jumpSection([], -1, 1)).toBe(-1);
  });
});

/** One pull request on the Reviews list, numbered `number`, in `group`. */
const review = (number: number, group: ReviewGroup): ReviewItemRead => ({
  repository_id: 'r1',
  repository_full_name: 'acme/api',
  number,
  title: `PR ${String(number)}`,
  url: `https://github.com/acme/api/pull/${String(number)}`,
  author_login: 'octo',
  state: 'open',
  group,
  review_state: 'pending',
  ci_state: 'success',
  created_at: null,
  updated_at: null,
  issues: [],
});

/** A Reviews read holding `items`. */
const reviewsOf = (items: ReviewItemRead[]): ReviewsRead => ({
  github_linked: true,
  counts: { needs_review: 0, changes_requested: 0, approved: 0 },
  items,
});

describe('reviewRequests', () => {
  it('keeps only the pull requests still waiting on the caller, in order', () => {
    const reviews = reviewsOf([
      review(1, 'needs_review'),
      review(2, 'changes_requested'),
      review(3, 'needs_review'),
      review(4, 'approved'),
    ]);

    expect(reviewRequests(reviews).map((item) => item.number)).toEqual([1, 3]);
  });

  it('lists no more than the limit', () => {
    const many = Array.from({ length: REVIEW_LIMIT + 3 }, (_, index) =>
      review(index, 'needs_review')
    );

    expect(reviewRequests(reviewsOf(many))).toHaveLength(REVIEW_LIMIT);
  });

  it('is empty before the Reviews read answers', () => {
    expect(reviewRequests(null)).toEqual([]);
  });
});

describe('greetingFor', () => {
  it('follows the clock', () => {
    expect(greetingFor(8)).toBe('Good morning');
    expect(greetingFor(14)).toBe('Good afternoon');
    expect(greetingFor(21)).toBe('Good evening');
  });
});

/** A team `id` the caller is or is not on, active unless `retiredAt` is set. */
const teamOf = (
  id: string,
  isMember: boolean,
  retiredAt: string | null = null
): TeamRead => ({
  id,
  workspace_id: 'ws-1',
  name: id,
  key_prefix: id.toUpperCase(),
  description: null,
  estimate_scale: 'off',
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
  is_member: isMember,
  retired_at: retiredAt,
});

describe('contextTeamIds', () => {
  it('reads the caller own active teams, before any focus row is known', () => {
    const teams = [
      teamOf('b', true),
      teamOf('a', true),
      teamOf('c', false),
      teamOf('d', true, '2026-09-18T00:00:00Z'),
    ];
    expect(contextTeamIds(teams, [])).toEqual(['a', 'b']);
  });

  it('reads every active team for a caller on none', () => {
    const teams = [
      teamOf('b', false),
      teamOf('a', false),
      teamOf('d', false, '2026-09-18T00:00:00Z'),
    ];
    expect(contextTeamIds(teams, [])).toEqual(['a', 'b']);
  });

  it('adds a team a focus row sits on outside the caller teams', () => {
    const teams = [teamOf('a', true), teamOf('c', false)];
    expect(contextTeamIds(teams, ['c', 'a'])).toEqual(['a', 'c']);
  });
});
