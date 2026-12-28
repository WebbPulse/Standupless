/**
 * The parent line above a sub-issue's title keeps a positive gap below it, so
 * the title under it is never pulled up underneath the line.
 */

import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import type { IssueRead } from '../../types/Api';
import IssueParentLine from './IssueParentLine';

vi.mock('@webbpulse/auth/react', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useQueryAuth: () => ({}),
}));

const parent: IssueRead = {
  id: 'iss-parent',
  workspace_id: 'ws-1',
  team_id: 't-1',
  key: 'OBS-9',
  number: 9,
  title: 'Issue per-project ingest keys',
  body: '',
  status_id: 'st-1',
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
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
};

/** Mounts the line inside a spaced stack above a title, as the issue page does. */
const renderLine = (): HTMLElement => {
  render(
    <MemoryRouter>
      <div className="space-y-6">
        <IssueParentLine
          workspaceId="ws-1"
          slug="mine"
          parentId={parent.id}
          known={[parent]}
          statuses={[]}
        />
        <h2>A sub-issue title long enough to wrap onto a second line</h2>
      </div>
    </MemoryRouter>
  );
  return screen.getByRole('link', {
    name: 'Sub-issue of OBS-9 Issue per-project ingest keys',
  });
};

describe('IssueParentLine', () => {
  it('keeps a positive gap below the line instead of overlapping the title', () => {
    const line = renderLine();
    const classes = [...line.classList];
    expect(classes.some((name) => /^-m[by]-/.test(name))).toBe(false);
    expect(classes).toContain('mb-3');
  });

  it('stays one row high and truncates the parent title', () => {
    const line = renderLine();
    expect(line).toHaveClass('h-6', 'max-w-full');
    expect(screen.getByText(parent.title)).toHaveClass('min-w-0', 'truncate');
  });
});
