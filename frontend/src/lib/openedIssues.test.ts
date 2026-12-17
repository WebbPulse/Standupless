/**
 * The hand-off of an opened issue's list row to the issue view: found by id
 * and by key, kept per workspace, dropped once old, and bounded in size.
 */

import { afterEach, describe, expect, it } from 'vitest';
import type { IssueRead } from '../types/Api';
import {
  OPENED_ISSUE_LIMIT,
  OPENED_ISSUE_TTL_MS,
  forgetOpenedIssues,
  openedIssue,
  rememberOpenedIssue,
} from './openedIssues';

/**
 * A list row with the given id and key.
 *
 * @param id - The issue's id.
 * @param key - The issue's key.
 * @returns The row.
 */
const row = (id: string, key: string): IssueRead => ({
  id,
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key,
  number: 1,
  title: `Issue ${key}`,
  body: null,
  status_id: 'st-todo',
  priority: 'none',
  assignee_id: null,
  label_ids: [],
  estimate: null,
  start_date: null,
  due_date: null,
  parent_id: null,
  cycle_id: null,
  project_id: null,
  progress: { total: 0, completed: 0 },
  created_by: 'user-1',
  created_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
});

describe('openedIssues', () => {
  afterEach(() => {
    forgetOpenedIssues();
  });

  it('finds a remembered row by its id and by its key', () => {
    const issue = row('iss-1', 'ENG-1');
    rememberOpenedIssue('ws-1', issue, 1000);

    expect(openedIssue('ws-1', 'iss-1', 1000)).toBe(issue);
    expect(openedIssue('ws-1', 'ENG-1', 1000)).toBe(issue);
  });

  it('keeps rows apart by workspace', () => {
    rememberOpenedIssue('ws-1', row('iss-1', 'ENG-1'), 1000);

    expect(openedIssue('ws-2', 'ENG-1', 1000)).toBeUndefined();
  });

  it('drops a row once it is older than the hand-off window', () => {
    rememberOpenedIssue('ws-1', row('iss-1', 'ENG-1'), 1000);

    expect(
      openedIssue('ws-1', 'ENG-1', 1000 + OPENED_ISSUE_TTL_MS)
    ).toBeDefined();
    expect(
      openedIssue('ws-1', 'ENG-1', 1001 + OPENED_ISSUE_TTL_MS)
    ).toBeUndefined();
  });

  it('remembers nothing outside a workspace', () => {
    rememberOpenedIssue('', row('iss-1', 'ENG-1'), 1000);

    expect(openedIssue('', 'ENG-1', 1000)).toBeUndefined();
  });

  it('holds only the latest rows', () => {
    for (let n = 0; n <= OPENED_ISSUE_LIMIT; n += 1) {
      rememberOpenedIssue('ws-1', row(`iss-${n}`, `ENG-${n}`), 1000);
    }

    expect(openedIssue('ws-1', 'ENG-0', 1000)).toBeUndefined();
    expect(openedIssue('ws-1', 'iss-0', 1000)).toBeUndefined();
    expect(
      openedIssue('ws-1', `ENG-${OPENED_ISSUE_LIMIT}`, 1000)
    ).toBeDefined();
    expect(openedIssue('ws-1', 'ENG-1', 1000)).toBeDefined();
  });
});
