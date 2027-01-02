/** Tests the report dialog: what it sends, and that it never claims a report it did not send. */

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError } from '@webbpulse/api-client';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LEGAL_CONTACT_EMAIL } from '../../lib/legal';
import type { ContentReportCreate } from '../../types/Api';
import ReportContentDialog from './ReportContentDialog';

const reportContent =
  vi.fn<(workspaceId: string, body: ContentReportCreate) => Promise<void>>();
const showToast = vi.fn<(message: string) => void>();
const onClose = vi.fn<() => void>();

vi.mock('../../api/discussion', () => ({
  reportContent: (workspaceId: string, body: ContentReportCreate) =>
    reportContent(workspaceId, body),
}));

vi.mock('../../lib/toast', () => ({
  showToast: (message: string) => {
    showToast(message);
  },
}));

/** Renders the dialog for one comment. */
const renderDialog = (): void => {
  render(
    <ReportContentDialog
      workspaceId="ws-1"
      target={{
        target_id: 'c-1',
        target_kind: 'comment',
        issue_id: 'iss-1',
      }}
      onClose={onClose}
    />
  );
};

beforeEach(() => {
  reportContent.mockReset();
  reportContent.mockResolvedValue(undefined);
  showToast.mockReset();
  onClose.mockReset();
});

describe('report dialog', () => {
  it('says what support receives before anything is sent', () => {
    renderDialog();

    expect(
      screen.getByText(
        /a copy of the text of this comment, a link to it, the workspace name, your name and email address/
      )
    ).toBeInTheDocument();
    expect(reportContent).not.toHaveBeenCalled();
  });

  it('sends the target with the trimmed reason, then closes', async () => {
    const user = userEvent.setup();
    renderDialog();

    await user.type(
      screen.getByLabelText('What is wrong? (optional)'),
      ' Threats '
    );
    await user.click(screen.getByRole('button', { name: 'Send report' }));

    await waitFor(() => {
      expect(onClose).toHaveBeenCalledTimes(1);
    });
    expect(reportContent).toHaveBeenCalledWith('ws-1', {
      target_id: 'c-1',
      target_kind: 'comment',
      issue_id: 'iss-1',
      reason: 'Threats',
    });
    expect(showToast).toHaveBeenCalledWith('Report sent to support');
  });

  it.each([
    [503, 'REPORT_NOT_SENT', 'Your report was not sent.'],
    [
      429,
      'REPORT_LIMIT_REACHED',
      'You have sent several reports in the last hour.',
    ],
  ])(
    'stays open and shows the support address on a %i',
    async (status, code, wording) => {
      reportContent.mockRejectedValue(
        new ApiError({
          status,
          statusText: 'Refused',
          body: {
            success: false,
            status,
            message: 'Internal server error.',
            request_id: 'req-1',
            error_code: code,
          },
          url: '/api/workspaces/ws-1/reports',
          method: 'POST',
        })
      );
      const user = userEvent.setup();
      renderDialog();

      await user.click(screen.getByRole('button', { name: 'Send report' }));

      expect(await screen.findByRole('alert')).toHaveTextContent(wording);
      expect(
        screen.getByRole('link', { name: LEGAL_CONTACT_EMAIL })
      ).toHaveAttribute('href', `mailto:${LEGAL_CONTACT_EMAIL}`);
      expect(onClose).not.toHaveBeenCalled();
      expect(showToast).not.toHaveBeenCalled();
      expect(screen.getByRole('button', { name: 'Send report' })).toBeEnabled();
    }
  );

  it('sends once and keeps focus on the button while sending', async () => {
    reportContent.mockReturnValue(new Promise(() => undefined));
    const user = userEvent.setup();
    renderDialog();

    await user.click(screen.getByRole('button', { name: 'Send report' }));
    const sending = screen.getByRole('button', { name: 'Sending' });
    await user.click(sending);

    expect(sending).toHaveFocus();
    expect(sending).toBeEnabled();
    expect(sending).toHaveAttribute('aria-disabled', 'true');
    expect(reportContent).toHaveBeenCalledTimes(1);
  });
});
