/**
 * Which list reads ask page one to count their groups, and how one group's
 * count is built from its rows held and page one's counts still unread.
 */

import { describe, expect, it } from 'vitest';
import type { StatusRead } from '../types/Api';
import { FOCUS_FIELD } from './focusGrouping';
import { expandTeamConfigs } from './teamConfig';
import {
  countedKeysOf,
  listGroupCount,
  topGroupField,
  withGroupTotals,
} from './groupTotals';

const STATUSES: StatusRead[] = [
  { id: 'a-todo', name: 'Todo', category: 'unstarted', position: 0 },
  { id: 'b-todo', name: ' todo ', category: 'unstarted', position: 0 },
  { id: 'a-done', name: 'Done', category: 'completed', position: 1 },
];

describe('withGroupTotals', () => {
  it('asks for assignee and project counts', () => {
    expect(
      withGroupTotals({ team_id: 't' }, { layout: 'list', groupBy: 'assignee' })
    ).toEqual({ team_id: 't', totals_by: 'assignee' });
    expect(
      withGroupTotals({ team_id: 't' }, { layout: 'list', groupBy: 'project' })
    ).toEqual({ team_id: 't', totals_by: 'project' });
  });

  it('asks for Focus counts, which the server also pages in section order', () => {
    expect(
      withGroupTotals(
        { assignee_id: 'me' },
        { layout: 'list', groupBy: FOCUS_FIELD }
      )
    ).toEqual({ assignee_id: 'me', totals_by: 'focus' });
  });

  it('keys a Focus group by its section', () => {
    expect(countedKeysOf(FOCUS_FIELD, 'urgent', STATUSES)).toEqual(['urgent']);
  });

  it.each([
    { assignee_id: 'me' },
    { creator_id: 'me' },
    { subscriber_id: 'me' },
    { assignee_id: ['user-1'] },
  ])('pages one person grouped by status in group order: %o', (query) => {
    expect(
      withGroupTotals(query, { layout: 'list', groupBy: 'status' })
    ).toEqual({ ...query, totals_by: 'status' });
  });

  it.each([
    { team_id: 't', assignee_id: 'me' },
    { assignee_id: ['user-1', 'user-2'] },
    { assignee_id: 'none' },
    { project_id: 'p' },
  ])('leaves a list no one person keys in its own order: %o', (query) => {
    expect(withGroupTotals(query, { layout: 'list', groupBy: 'status' })).toBe(
      query
    );
  });

  it('leaves a board of one person in its own order', () => {
    const query = { creator_id: 'me' };
    expect(withGroupTotals(query, { layout: 'board', groupBy: 'none' })).toBe(
      query
    );
  });

  it('leaves other groupings alone', () => {
    const query = { team_id: 't' };
    expect(
      withGroupTotals(query, { layout: 'list', groupBy: 'priority' })
    ).toBe(query);
    expect(withGroupTotals(query, { layout: 'board', groupBy: 'none' })).toBe(
      query
    );
  });
});

describe('topGroupField', () => {
  it('draws an ungrouped board by status', () => {
    expect(topGroupField({ layout: 'board', groupBy: 'none' })).toBe('status');
    expect(topGroupField({ layout: 'list', groupBy: 'none' })).toBe('none');
  });
});

describe('countedKeysOf', () => {
  it('merges every status id of one status group', () => {
    expect(countedKeysOf('status', 'unstarted:todo', STATUSES)).toEqual([
      'a-todo',
      'b-todo',
    ]);
  });

  it('names a workspace status once however many teams share it', () => {
    const shared: StatusRead = {
      id: 'ws-todo',
      name: 'Todo',
      category: 'unstarted',
      position: 0,
    };
    const statuses = expandTeamConfigs({
      workspace_statuses: [shared],
      workspace_labels: [],
      teams: Array.from({ length: 15 }, (_, index) => ({
        team_id: `team-${index}`,
        statuses: [],
        labels: [],
        members: [],
        cycles: [],
        hidden_status_ids: index === 0 ? ['ws-todo'] : [],
        hidden_label_ids: [],
      })),
    }).flatMap((team) => team.statuses);

    expect(statuses).toHaveLength(14);
    expect(countedKeysOf('status', 'unstarted:todo', statuses)).toEqual([
      'ws-todo',
    ]);
  });

  it('maps the triage group to its count key', () => {
    expect(countedKeysOf('status', 'triage', STATUSES)).toEqual(['triage']);
  });

  it('keys an assignee or project group by its id', () => {
    expect(countedKeysOf('assignee', 'user-1', STATUSES)).toEqual(['user-1']);
    expect(countedKeysOf('project', 'none', STATUSES)).toEqual(['none']);
  });

  it('counts nothing for a grouping page one does not count', () => {
    expect(countedKeysOf('label', 'lbl-1', STATUSES)).toBeNull();
  });
});

describe('listGroupCount', () => {
  it('adds the rows unread to the rows held', () => {
    expect(
      listGroupCount(
        { unread: { 'a-todo': 4, 'b-todo': 6 }, hasMore: true },
        ['a-todo', 'b-todo'],
        3
      )
    ).toEqual({
      total: 13,
      totalIsLowerBound: false,
      loadedCount: 3,
      hasMore: true,
    });
  });

  it('has no total without counts or once read whole', () => {
    expect(listGroupCount({ hasMore: true }, ['x'], 3).total).toBeNull();
    expect(
      listGroupCount({ unread: { x: 2 }, hasMore: true }, null, 3).total
    ).toBeNull();
    expect(
      listGroupCount({ unread: { x: 2 }, hasMore: false }, ['x'], 3).total
    ).toBeNull();
  });
});
