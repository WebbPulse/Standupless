/**
 * The projects a member's activity names: a project change names both the
 * project it left and the one it moved to, so both read with their names.
 */

import { describe, expect, it } from 'vitest';
import type { MemberActivityRead } from '../types/Api';
import { activityProjectIds } from './useMemberActivityContext';

/**
 * An issue change row moving `field` from one value to another.
 *
 * @param field - The field the change wrote.
 * @param from - The value before.
 * @param to - The value after.
 * @returns The activity row.
 */
const change = (
  field: string,
  from: unknown,
  to: unknown
): MemberActivityRead => ({
  type: 'issue_change',
  id: `${field}-${String(to)}`,
  created_at: '2026-12-01T00:00:00Z',
  issue_id: 'iss-1',
  issue_key: 'ENG-1',
  issue_title: 'Title',
  team_id: 'team-1',
  activity: {
    activity_id: 'act-1',
    issue_id: 'iss-1',
    actor_id: 'user-1',
    actor_kind: 'user',
    kind: 'field_changed',
    field,
    from,
    to,
    created_at: '2026-12-01T00:00:00Z',
  },
});

describe('activityProjectIds', () => {
  it('names the projects a project change moved between', () => {
    expect(
      activityProjectIds([
        change('project_id', 'pr-a', 'pr-b'),
        change('project_id', null, 'pr-c'),
        change('priority', 'pr-x', 'pr-y'),
        {
          ...change('project_id', 'pr-z', ''),
          type: 'comment',
          activity: null,
        },
      ])
    ).toEqual(['pr-a', 'pr-b', 'pr-c']);
  });
});
