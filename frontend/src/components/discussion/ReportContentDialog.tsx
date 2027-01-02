/**
 * Reports an issue or a comment to support. It says what support receives
 * before anything is sent, and claims success only once the API has accepted
 * the report. A report that failed shows the support address instead. The send
 * button stays focusable while sending, so focus never leaves the dialog.
 */

import type React from 'react';
import { useId, useState } from 'react';
import { reportContent } from '../../api/discussion';
import { errorCode, errorMessage } from '../../lib/errors';
import { LEGAL_CONTACT_EMAIL } from '../../lib/legal';
import { showToast } from '../../lib/toast';
import type { ContentReportTarget } from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Button from '../ui/button';
import Dialog from '../ui/dialog';
import Label from '../ui/label';
import { LINK_CLASS } from '../ui/link';

/** The most characters the API takes as a reason. */
const REASON_MAX = 2000;

/** The wording for refusals whose own message is withheld or names the address twice. */
const REFUSALS: Readonly<Record<string, string>> = {
  REPORT_NOT_SENT: 'Your report was not sent.',
  REPORT_LIMIT_REACHED: 'You have sent several reports in the last hour.',
};

/** What the dialog says when the failure has no wording of its own. */
const NOT_SENT = 'Your report was not sent.';

/** Props for ReportContentDialog. */
export interface ReportContentDialogProps {
  workspaceId: string;
  /** The issue or comment being reported. */
  target: ContentReportTarget;
  onClose: () => void;
}

/** Asks for an optional reason and sends the report. */
export const ReportContentDialog: React.FC<ReportContentDialogProps> = ({
  workspaceId,
  target,
  onClose,
}) => {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const reasonId = useId();
  const noun = target.target_kind;

  const send = async (): Promise<void> => {
    setBusy(true);
    setFailure(null);
    try {
      await reportContent(workspaceId, { ...target, reason: reason.trim() });
      showToast('Report sent to support');
      onClose();
    } catch (error: unknown) {
      setFailure(
        REFUSALS[errorCode(error) ?? ''] ?? errorMessage(error, NOT_SENT)
      );
      setBusy(false);
    }
  };

  return (
    <Dialog open onClose={onClose} title={`Report ${noun}`} size="sm">
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (!busy) void send();
        }}
        className="space-y-4"
      >
        <p className="text-sm text-text-muted">
          Report abuse, harassment or anything else that should not be here.
        </p>
        <p className="text-sm text-text-muted">
          {`This sends Standupless support a copy of the text of this ${noun}, a link to it, the workspace name, your name and email address, and what you write below. We do not tell anyone in the workspace.`}
        </p>
        <div className="space-y-1">
          <Label htmlFor={reasonId}>What is wrong? (optional)</Label>
          <textarea
            id={reasonId}
            rows={4}
            maxLength={REASON_MAX}
            value={reason}
            onChange={(event) => {
              setReason(event.target.value);
            }}
            className="w-full resize-none rounded-md border border-line bg-transparent px-2.5 py-2 text-sm text-text placeholder:text-text-faint focus:border-accent focus:outline-none"
          />
        </div>
        {failure !== null && (
          <div className="space-y-1">
            <ErrorAlert message={failure} />
            <p className="text-sm text-text-muted">
              You can email{' '}
              <a href={`mailto:${LEGAL_CONTACT_EMAIL}`} className={LINK_CLASS}>
                {LEGAL_CONTACT_EMAIL}
              </a>{' '}
              instead.
            </p>
          </div>
        )}
        <div className="flex justify-end gap-2">
          <Button type="button" size="sm" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="submit"
            size="sm"
            variant="primary"
            aria-disabled={busy}
            className="aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
          >
            {busy ? 'Sending' : 'Send report'}
          </Button>
        </div>
      </form>
    </Dialog>
  );
};

export default ReportContentDialog;
