/**
 * The workspace export in settings: one click exports every issue, archived
 * and triage ones included, and downloads it named after the workspace.
 */

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { IssueListFilters } from '../../api/issues';
import type { WorkspaceRead } from '../../types/Api';
import ExportSection from './ExportSection';

const exportIssuesCsv =
  vi.fn<(id: string, filters: IssueListFilters) => Promise<string>>();
const downloadText = vi.fn<(text: string, name: string) => void>();

vi.mock('../../api/issues', () => ({
  exportIssuesCsv: (id: string, filters: IssueListFilters) =>
    exportIssuesCsv(id, filters),
}));

vi.mock('../../lib/download', () => ({
  downloadText: (text: string, name: string) => {
    downloadText(text, name);
  },
  fileSlug: (name: string) => name,
  todayStamp: () => '2026-12-09',
}));

const workspace: WorkspaceRead = {
  id: 'ws-1',
  name: 'Acme',
  slug: 'acme',
  plan: 'free',
  created_at: '2026-10-01T00:00:00Z',
  role: 'admin',
  accent_color: null,
};

beforeEach(() => {
  exportIssuesCsv.mockReset();
  downloadText.mockReset();
});

describe('ExportSection', () => {
  it('exports archived and triage issues with the rest', async () => {
    exportIssuesCsv.mockResolvedValue('ID\r\nABC-1\r\n');
    render(<ExportSection workspace={workspace} />);

    await userEvent.click(
      screen.getByRole('button', { name: 'Export all issues' })
    );

    await waitFor(() => {
      expect(downloadText).toHaveBeenCalledWith(
        'ID\r\nABC-1\r\n',
        'acme-issues-2026-12-09.csv'
      );
    });
    expect(exportIssuesCsv).toHaveBeenCalledWith('ws-1', {
      include_archived: true,
      include_triage: true,
    });
  });
});
