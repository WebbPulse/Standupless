/**
 * Which list queries the local store answers, and with which rows: every
 * filter it decides matches the server's meaning, a query it cannot decide
 * exactly answers null, and closed work it has not read is named as pending
 * so a list never shows it as complete. Rows are read with this tab's
 * pending edits laid over them.
 */

import { beforeEach, describe, expect, it } from 'vitest';
import { StatusReadSchema } from '../../api/schemas.generated';
import type {
  IssueListFilters,
  IssueListSort,
  ListGroupTotalsBy,
  OrderedIssueRead,
} from '../../api/issues';
import { syncIssue, syncReference } from '../../test/localStore';
import { sortIssues } from '../issueView';
import { readLocalIssues } from './localIssues';
import { LocalMirror } from './mirror';
import type { SyncIssue, TeamCompleteness } from './types';

const CATEGORIES = [
  ['todo', 'unstarted'],
  ['doing', 'started'],
  ['done', 'completed'],
  ['dropped', 'cancelled'],
] as const;

let mirror: LocalMirror;

/**
 * Fills the mirror with two teams' statuses, cursors and rows.
 *
 * @param rows - The rows to hold.
 * @param completeness - Each team's completeness, `active` unless named.
 * @param cursors - Whether the teams have finished bootstrapping.
 */
const hold = (
  rows: SyncIssue[],
  completeness: Record<string, TeamCompleteness> = {},
  cursors = true
): void => {
  const reference = syncReference(['eng', 'ops']);
  for (const teamId of ['eng', 'ops']) {
    reference.team_statuses[teamId] = CATEGORIES.map(
      ([name, category], index) =>
        StatusReadSchema.parse({
          id: `${teamId}-${name}`,
          name,
          category,
          position: index,
        })
    );
  }
  mirror.apply({ kind: 'reference', reference });
  mirror.apply({
    kind: 'teams',
    upsert: ['eng', 'ops'].map((teamId) => ({
      team_id: teamId,
      cursor: cursors ? `c-${teamId}` : null,
      completeness: completeness[teamId] ?? 'active',
      last_viewed_at: 0,
    })),
    remove: [],
  });
  mirror.apply({ kind: 'issues', upsert: rows, remove: [] });
};

/**
 * The ids a query answers, sorted, or null when the store cannot answer it.
 *
 * @param query - The list's query.
 * @returns The ids.
 */
const ids = (query: IssueListFilters): string[] | null =>
  readLocalIssues(mirror, query)
    ?.issues.map((issue) => issue.id)
    .sort() ?? null;

beforeEach(() => {
  mirror = new LocalMirror();
});

describe('readLocalIssues', () => {
  it('answers a team list with its open rows and no description', () => {
    hold([syncIssue('1', 'eng'), syncIssue('2', 'ops')]);

    const read = readLocalIssues(mirror, { team_id: 'eng' });

    expect(read?.issues.map((issue) => issue.id)).toEqual(['1']);
    expect(read?.issues[0]?.body).toBeNull();
    expect(read?.issues[0]).not.toHaveProperty('revision');
  });

  it('answers an unchanged row with the same object, and a changed one with a new object', () => {
    hold([syncIssue('1', 'eng'), syncIssue('2', 'eng')]);
    const rowOf = (id: string): OrderedIssueRead | undefined =>
      readLocalIssues(mirror, { team_id: 'eng' })?.issues.find(
        (issue) => issue.id === id
      );
    const first = rowOf('1');
    const second = rowOf('2');

    mirror.apply({
      kind: 'issues',
      upsert: [{ ...syncIssue('2', 'eng'), title: 'Renamed' }],
      remove: [],
    });

    expect(first).toBeDefined();
    expect(rowOf('1')).toBe(first);
    expect(rowOf('2')).not.toBe(second);
    expect(rowOf('2')?.title).toBe('Renamed');

    mirror.overlay('edit-1', '1', { title: 'Edited' });
    expect(rowOf('1')?.title).toBe('Edited');
    mirror.drop('edit-1');
    expect(rowOf('1')).toBe(first);
  });

  it('filters on the edits laid over a row, not the row stored', () => {
    hold([syncIssue('1', 'eng'), syncIssue('2', 'eng')]);
    mirror.overlay('edit-1', '1', { status_id: 'eng-doing' });

    expect(ids({ team_id: 'eng', status_id: 'eng-doing' })).toEqual(['1']);
    expect(ids({ team_id: 'eng', status_id: 'eng-todo' })).toEqual(['2']);

    mirror.drop('edit-1');
    expect(ids({ team_id: 'eng', status_id: 'eng-doing' })).toEqual([]);
  });

  it('reads several named teams together', () => {
    hold([syncIssue('1', 'eng'), syncIssue('2', 'ops')]);

    expect(ids({ team_id_in: ['eng', 'ops'] })).toEqual(['1', '2']);
  });

  it.each<[string, IssueListFilters, string[]]>([
    ['status', { status_id: 'eng-doing' }, ['b']],
    ['status not', { status_id_not: ['eng-doing'] }, ['a', 'c', 'd', 'e', 'f']],
    ['category', { status_category: 'started' }, ['b']],
    ['category not', { status_category_not: 'unstarted' }, ['b', 'f']],
    ['assignee', { assignee_id: 'u1' }, ['a']],
    ['unassigned', { assignee_id: 'none' }, ['b', 'c', 'd', 'e', 'f']],
    ['assignee not', { assignee_id_not: 'u1' }, ['b', 'c', 'd', 'e', 'f']],
    ['priority', { priority: ['high', 'urgent'] }, ['c']],
    ['label any of', { label_id: ['l1', 'l2'] }, ['d', 'e']],
    ['unlabelled', { label_id: 'none' }, ['a', 'b', 'c', 'f']],
    ['label all of', { label_id_all: ['l1', 'l2'] }, ['e']],
    ['label none of', { label_id_not: 'l2' }, ['a', 'b', 'c', 'd', 'f']],
    ['project', { project_id: 'p1' }, ['a']],
    ['no project', { project_id: 'none' }, ['b', 'c', 'd', 'e', 'f']],
    ['top level', { parent_id: 'none' }, ['a', 'b', 'c', 'd', 'f']],
    ['under a parent', { parent_id: 'a' }, ['e']],
    ['cycle', { cycle_id: 'cy1' }, ['b']],
    ['labelled', { label_id_not: 'none' }, ['d', 'e']],
    ['estimate', { estimate: '3' }, ['c']],
    ['estimate in any case', { estimate: 'xl' }, ['d']],
    ['no estimate', { estimate: 'none' }, ['a', 'b', 'e', 'f']],
    ['estimated', { estimate_not: 'none' }, ['c', 'd']],
    ['creator', { creator_id: 'u9' }, ['d']],
    ['comma separated text', { label_id: 'l1,l2' }, ['d', 'e']],
    ['cancelled, spelled canceled', { status_category: 'canceled' }, ['f']],
  ])('filters by %s as the server does', (_name, filters, expected) => {
    hold([
      syncIssue('a', 'eng', { assignee_id: 'u1', project_id: 'p1' }),
      syncIssue('b', 'eng', { status_id: 'eng-doing', cycle_id: 'cy1' }),
      syncIssue('c', 'eng', { priority: 'high', estimate: '3' }),
      syncIssue('d', 'eng', {
        label_ids: ['l1'],
        created_by: 'u9',
        estimate: 'XL',
      }),
      syncIssue('e', 'eng', { label_ids: ['l1', 'l2'], parent_id: 'a' }),
      syncIssue('f', 'eng', { status_id: 'eng-dropped', estimate: '' }),
    ]);

    expect(ids({ team_id: 'eng', ...filters })).toEqual(expected);
  });

  it('leaves out archived, deleted and triage rows unless asked for', () => {
    hold([
      syncIssue('open', 'eng'),
      syncIssue('archived', 'eng', { archived_at: '2026-12-01T00:00:00Z' }),
      syncIssue('deleted', 'eng', { deleted_at: '2026-12-01T00:00:00Z' }),
      syncIssue('triage', 'eng', { in_triage: true }),
    ]);

    expect(ids({ team_id: 'eng' })).toEqual(['open']);
    expect(ids({ team_id: 'eng', include_triage: true })).toEqual([
      'open',
      'triage',
    ]);
  });

  it.each<[string, IssueListFilters]>([
    ['a workspace-wide list', {}],
    ['a text search', { team_id: 'eng', content: 'x' }],
    ['the caller', { team_id: 'eng', assignee_id: 'me' }],
    ['a relative cycle', { team_id: 'eng', cycle_id: 'current' }],
    ['the caller’s teams', { team_id_in: 'my_teams' }],
    ['any-of matching', { team_id: 'eng', match: 'any', priority: 'high' }],
    ['a customer filter', { team_id: 'eng', customer_id: 'c1' }],
    ['condition groups', { team_id: 'eng', groups: '[]' }],
    ['sub-team rollup', { team_id: 'eng', include_sub_teams: true }],
    ['archived work included', { team_id: 'eng', include_archived: true }],
    ['archived work alone', { team_id: 'eng', archived_only: true }],
    ['a customer sort', { team_id: 'eng', sort: 'customer_revenue_desc' }],
    ['a team the store does not hold', { team_id: 'design' }],
  ])(
    'answers null for %s, so the list reads from the server',
    (_name, query) => {
      hold([syncIssue('1', 'eng')]);

      expect(readLocalIssues(mirror, query)).toBeNull();
    }
  );

  it('keeps a triage row out of the status it will land in', () => {
    hold([syncIssue('1', 'eng'), syncIssue('2', 'eng', { in_triage: true })]);

    expect(
      ids({ team_id: 'eng', include_triage: true, status_id: 'eng-todo' })
    ).toEqual(['1']);
  });

  it.each<[ListGroupTotalsBy]>([['assignee'], ['project'], ['focus']])(
    'answers a list grouped by %s, whose counts come from its own rows',
    (totals_by) => {
      hold([syncIssue('1', 'eng')], { eng: 'full' });

      expect(ids({ team_id: 'eng', totals_by })).toEqual(['1']);
    }
  );

  it.each<[IssueListSort, boolean, string[]]>([
    ['updated_desc', false, ['3', '2', '1']],
    ['updated_desc', true, ['1', '2', '3']],
    ['created_desc', false, ['3', '2', '1']],
    ['due_asc', false, ['1', '2', '3']],
    ['due_asc', true, ['3', '2', '1']],
    ['start_asc', false, ['1', '2', '3']],
    ['sla_asc', false, ['1', '2', '3']],
    ['manual', false, ['1', '2', '3']],
  ])(
    'breaks %s ties by id as the server does, reversed %s',
    (sort, reverse, expected) => {
      hold(
        ['2', '3', '1'].map((id) => syncIssue(id, 'eng')),
        { eng: 'full' }
      );

      const read = readLocalIssues(mirror, { team_id: 'eng', sort, reverse });

      expect(
        sortIssues(read?.issues ?? [], sort, { reverse }).map(({ id }) => id)
      ).toEqual(expected);
    }
  );

  it('answers null while a team is still bootstrapping', () => {
    hold([syncIssue('1', 'eng')], {}, false);

    expect(readLocalIssues(mirror, { team_id: 'eng' })).toBeNull();
  });

  it('names the closed statuses it has not read, and none once the team is full', () => {
    hold([syncIssue('1', 'eng')]);

    const partial = readLocalIssues(mirror, { team_id: 'eng' });
    expect(partial?.closedPendingTeams).toEqual(['eng']);
    expect([...(partial?.closedPendingStatuses ?? [])].sort()).toEqual([
      'eng-done',
      'eng-dropped',
    ]);

    mirror.apply({
      kind: 'teams',
      upsert: [
        {
          team_id: 'eng',
          cursor: 'c',
          completeness: 'full',
          last_viewed_at: 0,
        },
      ],
      remove: [],
    });
    const full = readLocalIssues(mirror, { team_id: 'eng' });
    expect(full?.closedPendingTeams).toEqual([]);
    expect(full?.closedPendingStatuses.size).toBe(0);
  });

  it('needs no closed work when the filter rules closed statuses out', () => {
    hold([syncIssue('1', 'eng')]);

    const read = readLocalIssues(mirror, {
      team_id: 'eng',
      status_category: ['unstarted', 'started'],
    });

    expect(read?.closedPendingTeams).toEqual([]);
  });
});
