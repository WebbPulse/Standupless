/**
 * The row prefix on phones. Tree connectors are drawn from a slot placed after
 * the disclosure and key cells, so in a nested list every row must keep the
 * same prefix width on phones or the lines break apart; a flat list keeps its
 * compact phone layout.
 */

import { render, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../../api/issues';
import { defaultViewState, type IssueContext } from '../../../lib/issueView';
import { IssueViewEnvContext, type IssueViewEnv } from './IssueViewContext';
import { IssueListRow, type IssueTreePlace } from './ListRows';

const issue = (overrides: Partial<OrderedIssueRead>): OrderedIssueRead => ({
  id: 'iss-1',
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: 'ENG-697',
  number: 697,
  title: 'Issue 697',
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
  ...overrides,
});

const context: IssueContext = {
  statuses: [
    {
      id: 'st-todo',
      name: 'Todo',
      category: 'unstarted',
      position: 0,
      team_id: 'team-1',
    },
  ],
  labels: [],
  people: [],
  projects: [],
  cycles: [],
};

/** A viewer's env that can select rows but has none selected. */
const env: IssueViewEnv = {
  slug: 'acme',
  state: defaultViewState(),
  context,
  forTeam: () => context,
  scaleFor: () => 'off',
  canEdit: false,
  update: vi.fn(),
  createLabel: () => Promise.resolve(null),
  focusedId: null,
  selected: new Set(),
  selectable: true,
  peekedKey: null,
  focus: vi.fn(),
  toggleSelected: vi.fn(),
  peek: vi.fn(),
};

/**
 * A place in a nested list.
 *
 * @param depth - How deep the row is nested.
 * @param childCount - How many sub-issues the row has.
 * @returns The row's tree place, unfolded.
 */
const place = (depth: number, childCount: number): IssueTreePlace => ({
  depth,
  childCount,
  expanded: true,
  onToggle: vi.fn(),
  guide: { last: false, continues: [] },
});

/**
 * Renders one list row.
 *
 * @param tree - Where the row sits in a nested list, or undefined for a flat list.
 * @returns The rendered row element.
 */
const renderRow = (tree: IssueTreePlace | undefined): HTMLElement => {
  const { container } = render(
    <MemoryRouter>
      <IssueViewEnvContext.Provider value={env}>
        <ul>
          <IssueListRow
            issue={issue({ parent_id: tree === undefined ? null : 'iss-5' })}
            tree={tree}
          />
        </ul>
      </IssueViewEnvContext.Provider>
    </MemoryRouter>
  );
  return within(container).getByRole('listitem');
};

/**
 * Finds a named slot in a row.
 *
 * @param row - The rendered row.
 * @param slot - The slot's data-slot name.
 * @returns The slot element.
 * @throws Error when the row has no such slot.
 */
const slotOf = (row: HTMLElement, slot: string): Element => {
  const found = row.querySelector(`[data-slot="${slot}"]`);
  if (found === null) throw new Error(`no ${slot} slot`);
  return found;
};

describe('IssueListRow prefix on phones', () => {
  it('keeps a childless sub-issue key at the fixed column width', () => {
    const row = renderRow(place(1, 0));
    expect(slotOf(row, 'key')).not.toHaveClass('max-sm:w-auto!');
  });

  it('keeps a childless sub-issue disclosure slot as a placeholder', () => {
    const row = renderRow(place(1, 0));
    expect(slotOf(row, 'select')).not.toHaveClass('max-sm:hidden');
    expect(slotOf(row, 'disclosure')).toHaveClass('w-5');
  });

  it('gives a parent and its childless sub-issue the same prefix classes', () => {
    const parentRow = renderRow(place(0, 2));
    const parentSelect = slotOf(parentRow, 'select').className;
    const parentKey = slotOf(parentRow, 'key').className;
    const childRow = renderRow(place(1, 0));
    expect(slotOf(childRow, 'select').className).toBe(parentSelect);
    expect(slotOf(childRow, 'key').className).toBe(parentKey);
  });

  it('lets a flat list shrink the key and hide the select slot', () => {
    const row = renderRow(undefined);
    expect(slotOf(row, 'key')).toHaveClass('max-sm:w-auto!');
    expect(slotOf(row, 'select')).toHaveClass('max-sm:hidden');
  });
});

describe('IssueListRow on a phone with more than its title', () => {
  const child = issue({ parent_id: 'iss-parent' });

  /**
   * Renders one row that names its parent.
   *
   * @param row - The sub-issue to render.
   * @param tree - Where the row sits in a nested list, or undefined for a flat list.
   * @param selected - The selected issue ids.
   * @returns The row's parent key link.
   */
  const parentLink = (
    row: OrderedIssueRead,
    tree?: IssueTreePlace,
    selected: string[] = []
  ): HTMLElement => {
    const { container } = render(
      <MemoryRouter>
        <IssueViewEnvContext.Provider
          value={{
            ...env,
            selected: new Set(selected),
            parentOf: () => ({
              id: 'iss-parent',
              key: 'ENG-573',
              title: 'The parent',
            }),
          }}
        >
          <ul>
            <IssueListRow issue={row} tree={tree} />
          </ul>
        </IssueViewEnvContext.Provider>
      </MemoryRouter>
    );
    return within(container).getByRole('link', { name: /^Parent issue/ });
  };

  it('keeps the parent key while nothing else crowds the title', () => {
    expect(parentLink(child)).not.toHaveClass('max-sm:hidden');
  });

  it.each([
    ['blocked', { blocked_by_open_count: 1 }],
    ['blocking', { blocking_count: 2 }],
    ['archived', { archived_at: '2026-09-20T00:00:00Z' }],
  ])('drops the parent key on a row marked %s', (_, overrides) => {
    expect(parentLink({ ...child, ...overrides })).toHaveClass('max-sm:hidden');
  });

  it('drops the parent key in a nested list', () => {
    expect(parentLink(child, place(0, 0))).toHaveClass('max-sm:hidden');
  });

  it('drops the parent key while selecting', () => {
    expect(parentLink(child, undefined, ['iss-1'])).toHaveClass(
      'max-sm:hidden'
    );
  });
});
