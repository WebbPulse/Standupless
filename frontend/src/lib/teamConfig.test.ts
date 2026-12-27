import { describe, expect, it } from 'vitest';
import {
  expandTeamConfigs,
  TeamConfigArraySchema,
  TeamConfigBodySchema,
} from './teamConfig';
import type { LabelRead, StatusRead, TeamConfigListRead } from '../types/Api';

/**
 * A status row as the API answers it.
 *
 * @param id - The status id.
 * @param name - The status name.
 * @param position - The status position.
 * @param scope - Where the status comes from.
 * @returns The status.
 */
const status = (
  id: string,
  name: string,
  position: number,
  scope: StatusRead['scope'] = 'workspace'
): StatusRead => ({
  id,
  name,
  category: 'started',
  position,
  color: null,
  icon: null,
  scope,
  hidden: false,
  inherited_name: null,
  description: null,
  inherited_description: null,
});

/**
 * A label row as the API answers it.
 *
 * @param id - The label id.
 * @param name - The label name.
 * @param scope - Where the label comes from.
 * @returns The label.
 */
const label = (
  id: string,
  name: string,
  scope: LabelRead['scope'] = 'workspace'
): LabelRead => ({
  id,
  name,
  color: '#112233',
  description: null,
  scope,
  hidden: false,
  inherited_name: null,
  is_group: false,
  allow_multiple: false,
  parent_id: null,
});

/**
 * A body with two workspace statuses and labels and two teams: one that
 * inherits them untouched and one with its own rows, a rename and a hide.
 *
 * @returns The body.
 */
const body = (): TeamConfigListRead => ({
  workspace_statuses: [status('S1', 'Review', 2), status('S2', 'QA', 3)],
  workspace_labels: [label('L1', 'bug'), label('L2', 'Feature')],
  teams: [
    {
      team_id: 'PLAIN',
      statuses: [],
      labels: [],
      hidden_status_ids: [],
      hidden_label_ids: [],
      members: [],
      cycles: [],
    },
    {
      team_id: 'TWEAKED',
      statuses: [
        status('T1', 'Backlog', 0, 'team'),
        { ...status('S2', 'Verify', 3), inherited_name: 'QA' },
      ],
      labels: [label('T2', 'api', 'team')],
      hidden_status_ids: ['S1'],
      hidden_label_ids: ['L2'],
      members: [],
      cycles: [],
    },
  ],
});

describe('expandTeamConfigs', () => {
  it('gives a team that overrides nothing every workspace row', () => {
    const [plain] = expandTeamConfigs(body());
    expect(plain?.statuses.map((row) => row.id)).toEqual(['S1', 'S2']);
    expect(plain?.labels.map((row) => row.id)).toEqual(['L1', 'L2']);
  });

  it('drops hidden rows, puts renames in place and orders as the team routes do', () => {
    const [, tweaked] = expandTeamConfigs(body());
    expect(tweaked?.statuses.map((row) => [row.id, row.name])).toEqual([
      ['T1', 'Backlog'],
      ['S2', 'Verify'],
    ]);
    expect(tweaked?.labels.map((row) => row.name)).toEqual(['api', 'bug']);
  });

  it('orders labels by lowercased name, then id', () => {
    const expanded = expandTeamConfigs({
      ...body(),
      workspace_labels: [
        label('B', 'same'),
        label('A', 'Same'),
        label('C', 'a'),
      ],
    });
    expect(expanded[0]?.labels.map((row) => row.id)).toEqual(['C', 'A', 'B']);
  });

  it('rebuilds configs the shared cache schema accepts', () => {
    expect(
      TeamConfigArraySchema.safeParse(expandTeamConfigs(body())).success
    ).toBe(true);
  });
});

describe('TeamConfigBodySchema', () => {
  it('reads a body that still sends every team its full lists the same', () => {
    const full = {
      teams: [
        {
          team_id: 'OLD',
          statuses: [status('S1', 'Review', 2)],
          labels: [label('L1', 'bug')],
          members: [],
          cycles: [],
        },
      ],
    };
    const parsed = TeamConfigBodySchema.parse(full);
    const [team] = expandTeamConfigs(parsed);
    expect(team?.statuses.map((row) => row.id)).toEqual(['S1']);
    expect(team?.labels.map((row) => row.id)).toEqual(['L1']);
  });
});
