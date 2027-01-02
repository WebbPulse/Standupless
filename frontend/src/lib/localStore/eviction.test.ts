/**
 * Eviction under a budget: closed work first, the team viewed longest ago
 * first, then cached descriptions least recently read first, and never what
 * a view holds or any open work.
 */

import { describe, expect, it } from 'vitest';
import { syncIssue } from '../../test/localStore';
import { estimateBytes, isClosedIssue, planEviction } from './eviction';
import type { BodyEntry, TeamMeta } from './types';

const CLOSED = { completed_at: '2026-12-01T00:00:00Z' };

/**
 * A team's record.
 *
 * @param id - The team.
 * @param lastViewedAt - When it was last viewed.
 * @returns The record, holding closed work.
 */
const fullTeam = (id: string, lastViewedAt: number): TeamMeta => ({
  team_id: id,
  cursor: 'c',
  completeness: 'full',
  last_viewed_at: lastViewedAt,
});

/**
 * A cached description.
 *
 * @param id - The issue.
 * @param lastReadAt - When it was last read.
 * @returns The entry.
 */
const body = (id: string, lastReadAt: number): BodyEntry => ({
  key: `${id}:v1`,
  id,
  team_id: id.charAt(0),
  body_version: 'v1',
  body: 'x'.repeat(100),
  last_read_at: lastReadAt,
});

const issues = [
  syncIssue('a1', 'a'),
  syncIssue('a9', 'a', CLOSED),
  syncIssue('b1', 'b'),
  syncIssue('b9', 'b', CLOSED),
];

describe('planEviction', () => {
  it('drops nothing while the store fits', () => {
    expect(
      planEviction({
        budgetBytes: Number.MAX_SAFE_INTEGER,
        issues,
        bodies: [body('a1', 1)],
        teams: [fullTeam('a', 1)],
        heldTeamIds: new Set(),
        heldIssueIds: new Set(),
      })
    ).toEqual({ closedTeamIds: [], issueIds: [], bodyKeys: [] });
  });

  it('drops closed work of the team viewed longest ago first, and no open work', () => {
    const open = estimateBytes(issues[0]) + estimateBytes(issues[2]);
    const oneClosed = estimateBytes(issues[1]);
    const plan = planEviction({
      budgetBytes: open + oneClosed,
      issues,
      bodies: [],
      teams: [fullTeam('a', 5), fullTeam('b', 1)],
      heldTeamIds: new Set(),
      heldIssueIds: new Set(),
    });

    expect(plan.closedTeamIds).toEqual(['b']);
    expect(plan.issueIds).toEqual(['b9']);
  });

  it('drops closed work before any cached description, then descriptions by least recent read', () => {
    const plan = planEviction({
      budgetBytes: 1,
      issues,
      bodies: [body('a1', 9), body('b1', 2)],
      teams: [fullTeam('a', 1), fullTeam('b', 2)],
      heldTeamIds: new Set(),
      heldIssueIds: new Set(),
    });

    expect(plan.closedTeamIds).toEqual(['a', 'b']);
    expect(plan.issueIds).toEqual(['a9', 'b9']);
    expect(plan.bodyKeys).toEqual(['b1:v1', 'a1:v1']);
  });

  it('never drops a held team, a held issue or a held issue’s description', () => {
    const plan = planEviction({
      budgetBytes: 1,
      issues,
      bodies: [body('b9', 1)],
      teams: [fullTeam('a', 1), fullTeam('b', 2)],
      heldTeamIds: new Set(['a']),
      heldIssueIds: new Set(['b9']),
    });

    expect(plan.closedTeamIds).toEqual(['b']);
    expect(plan.issueIds).toEqual([]);
    expect(plan.bodyKeys).toEqual([]);
  });

  it('leaves a team that holds open work only alone', () => {
    const plan = planEviction({
      budgetBytes: 1,
      issues,
      bodies: [],
      teams: [{ ...fullTeam('a', 1), completeness: 'active' }],
      heldTeamIds: new Set(),
      heldIssueIds: new Set(),
    });

    expect(plan.closedTeamIds).toEqual([]);
    expect(plan.issueIds).toEqual([]);
  });
});

describe('isClosedIssue', () => {
  it('counts completed and cancelled work as closed', () => {
    expect(isClosedIssue(syncIssue('x', 'a'))).toBe(false);
    expect(isClosedIssue(syncIssue('x', 'a', CLOSED))).toBe(true);
    expect(
      isClosedIssue(syncIssue('x', 'a', { cancelled_at: '2026-12-01' }))
    ).toBe(true);
  });
});
