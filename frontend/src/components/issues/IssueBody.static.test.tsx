/**
 * The description before its editor has loaded. Covers that the static text
 * keeps its spaces as the editor does, so the swap lays out the same lines.
 */

import { readFileSync } from 'node:fs';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { IssueRead } from '../../types/Api';
import IssueBody from './IssueBody';

vi.mock('../editor/RichMarkdownEditor', () => new Promise(() => undefined));

/** The white-space rule both surfaces have to share. */
const SPACING = 'whitespace-pre-wrap';

/** The issue whose description is waiting on its editor. */
const issue: IssueRead = {
  id: 'iss-1',
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: 'ENG-1',
  number: 1,
  title: 'Cache the token',
  body: 'Some words',
  status_id: 'st-1',
  priority: 'high',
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

describe('the description before its editor loads', () => {
  it('spaces its text by the rule the editor uses', () => {
    render(
      <IssueBody workspaceId="ws-1" issue={issue} canEdit onSaved={vi.fn()} />
    );

    expect(
      screen.getByText('Some words').closest(`.${SPACING}`)
    ).not.toBeNull();
    expect(
      readFileSync('src/components/editor/richMarkdown.css', 'utf8')
    ).toMatch(new RegExp(`^\\.rich-markdown \\{[^}]*${SPACING}`, 'm'));
  });
});
