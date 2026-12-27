/**
 * What the store drops when it outgrows its budget. Closed issues go first, a
 * whole team at a time, the team viewed longest ago first, and that team falls
 * back to holding open work only. Cached descriptions go next, least recently
 * read first. Nothing a view holds open is dropped, and open work never is.
 */

import type { BodyEntry, SyncIssue, TeamMeta } from './types';

/** The store's budget on the device, in bytes. */
export const LOCAL_STORE_BUDGET_BYTES = 200 * 1024 * 1024;

/** What eviction plans against. */
export interface EvictionInput {
  /** The budget to fit in, in bytes. */
  budgetBytes: number;
  /** Every issue held. */
  issues: Iterable<SyncIssue>;
  /** Every cached description held. */
  bodies: Iterable<BodyEntry>;
  /** What is known about each team. */
  teams: Iterable<TeamMeta>;
  /** Teams a view holds open. */
  heldTeamIds: ReadonlySet<string>;
  /** Issues a view holds open. */
  heldIssueIds: ReadonlySet<string>;
}

/** What eviction drops. */
export interface EvictionPlan {
  /** Teams whose closed issues are dropped, which fall back to `active`. */
  closedTeamIds: string[];
  /** The closed issues dropped. */
  issueIds: string[];
  /** The cached descriptions dropped. */
  bodyKeys: string[];
}

/**
 * Estimates what a value takes on the device, two bytes per character of its JSON.
 *
 * @param value - Any JSON value.
 * @returns The estimate in bytes.
 */
export const estimateBytes = (value: unknown): number =>
  (JSON.stringify(value) ?? '').length * 2;

/**
 * Whether an issue is finished work, completed or cancelled.
 *
 * @param issue - The issue.
 * @returns True for closed issues.
 */
export const isClosedIssue = (issue: SyncIssue): boolean =>
  issue.completed_at !== null || issue.cancelled_at !== null;

/**
 * Plans what to drop to fit the budget.
 *
 * @param input - What is held, what views hold open, and the budget.
 * @returns What to drop, empty when the store already fits.
 */
export const planEviction = (input: EvictionInput): EvictionPlan => {
  const plan: EvictionPlan = { closedTeamIds: [], issueIds: [], bodyKeys: [] };
  const issues = [...input.issues];
  const bodies = [...input.bodies];
  let total =
    issues.reduce((sum, issue) => sum + estimateBytes(issue), 0) +
    bodies.reduce((sum, body) => sum + estimateBytes(body), 0);
  if (total <= input.budgetBytes) return plan;

  const candidates = [...input.teams]
    .filter(
      (team) =>
        team.completeness === 'full' && !input.heldTeamIds.has(team.team_id)
    )
    .sort((a, b) => a.last_viewed_at - b.last_viewed_at);
  for (const team of candidates) {
    if (total <= input.budgetBytes) break;
    plan.closedTeamIds.push(team.team_id);
    for (const issue of issues) {
      if (
        issue.team_id === team.team_id &&
        isClosedIssue(issue) &&
        !input.heldIssueIds.has(issue.id)
      ) {
        plan.issueIds.push(issue.id);
        total -= estimateBytes(issue);
      }
    }
  }

  const evictableBodies = bodies
    .filter((body) => !input.heldIssueIds.has(body.id))
    .sort((a, b) => a.last_read_at - b.last_read_at);
  for (const body of evictableBodies) {
    if (total <= input.budgetBytes) break;
    plan.bodyKeys.push(body.key);
    total -= estimateBytes(body);
  }
  return plan;
};
