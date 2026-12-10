/**
 * Unlinks a pull request that named the wrong issue. The server keeps it
 * unlinked, so later edits, merges and syncs of the pull request neither link
 * it again nor move the issue. When the pull request had moved the issue's
 * status, the dialog offers to move it back, checked by default since a
 * mislinked pull request's move is the mistake being undone.
 */

import type React from 'react';
import { useState } from 'react';
import { invalidateQueries } from '@webbpulse/api-client/react';
import { unlinkPullRequest } from '../../api/integrations';
import { errorMessage } from '../../lib/errors';
import { activityKey, githubLinksKey, issueKey } from '../../lib/queryKeys';
import {
  pullRequestReference,
  unlinkedMessage,
} from '../../lib/pullRequestUnlink';
import { showToast } from '../../lib/toast';
import type { GithubIssueLinkRead } from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Button from '../ui/button';
import Checkbox from '../ui/checkbox';
import Dialog from '../ui/dialog';

/** Props for UnlinkPullRequestDialog. */
export interface UnlinkPullRequestDialogProps {
  workspaceId: string;
  issueId: string;
  /** The issue key, such as ENG-12, which names the issue in the copy. */
  issueKey?: string | undefined;
  /** The link to remove, or null while the dialog is closed. */
  link: GithubIssueLinkRead | null;
  onClose: () => void;
}

/** The confirmation inside the dialog, mounted fresh for each link. */
const UnlinkForm: React.FC<
  Omit<UnlinkPullRequestDialogProps, 'link'> & { link: GithubIssueLinkRead }
> = ({ workspaceId, issueId, issueKey: key, link, onClose }) => {
  const moved = link.applied_status_id !== null;
  const [revert, setRevert] = useState(moved);
  const [saving, setSaving] = useState(false);
  const [failure, setFailure] = useState<unknown>(null);
  const reference = pullRequestReference(link);
  const reverting = moved && revert;

  const submit = (event: React.FormEvent): void => {
    event.preventDefault();
    if (saving) return;
    setSaving(true);
    setFailure(null);
    unlinkPullRequest(workspaceId, issueId, {
      link_id: link.link_id,
      revert_status: reverting,
    })
      .then((result) => {
        invalidateQueries([
          githubLinksKey(workspaceId, issueId),
          activityKey(issueId),
          issueKey(workspaceId, issueId),
          ...(key === undefined ? [] : [issueKey(workspaceId, key)]),
        ]);
        showToast(unlinkedMessage(reference, result, reverting));
        onClose();
      })
      .catch((error: unknown) => {
        setFailure(error);
        setSaving(false);
      });
  };

  return (
    <form className="space-y-3" onSubmit={submit}>
      <p className="text-sm text-text-muted">
        {reference} {link.pr_title} stops showing on {key ?? 'this issue'}, and
        later syncs will not link it again.
      </p>
      {moved && (
        <Checkbox
          label="Move the issue back to the status it had before this pull request moved it"
          checked={revert}
          onChange={(event) => {
            setRevert(event.target.checked);
          }}
        />
      )}
      {failure !== null && (
        <ErrorAlert
          message={errorMessage(failure, 'Could not unlink that pull request.')}
        />
      )}
      <div className="flex justify-end gap-2 pt-1">
        <Button variant="ghost" size="sm" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" variant="danger" size="sm" disabled={saving}>
          {saving ? 'Unlinking' : 'Unlink'}
        </Button>
      </div>
    </form>
  );
};

/** The unlink pull request modal, open while a link is chosen. */
export const UnlinkPullRequestDialog: React.FC<
  UnlinkPullRequestDialogProps
> = ({ link, ...props }) => (
  <Dialog
    open={link !== null}
    onClose={props.onClose}
    title="Unlink pull request"
    size="sm"
  >
    {link !== null && <UnlinkForm key={link.link_id} link={link} {...props} />}
  </Dialog>
);

export default UnlinkPullRequestDialog;
