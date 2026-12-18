/**
 * The outstanding invites of one workspace: creating them, revoking them, and
 * showing a new invite's token. The token comes back on creation only and is
 * never readable again, so it is held in state and surfaced until dismissed.
 * A member the workspace lets invite sees the form alone, offering member or
 * guest, because listing and revoking others' invites stays with admins.
 * Whoever may invite also manages the workspace's reusable invite link.
 */

import type React from 'react';
import { useState } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import {
  usePolledQuery,
  useMutationWithRefetch,
} from '@webbpulse/api-client/react';
import { createInvite, listInvites, revokeInvite } from '../../api/workspaces';
import { canManageMembers, roleLabel } from '../../lib/capabilities';
import { errorMessage } from '../../lib/errors';
import {
  inviteLink,
  invitesKey,
  memberDirectoryKey,
} from '../../lib/queryKeys';
import type {
  InviteCreatedRead,
  InviteRole,
  WorkspaceRead,
} from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Badge from '../ui/badge';
import Button from '../ui/button';
import Field from '../ui/field';
import { SelectField } from '../ui/select';
import OneTimeSecretNotice from '../ui/one-time-secret';
import Spinner from '../ui/spinner';
import InviteLinkSection from './InviteLinkSection';
import { InviteReadArraySchema } from '../../api/derivedSchemas';

/** Props for InvitesSection: the workspace whose invites are shown. */
export interface InvitesSectionProps {
  workspace: WorkspaceRead;
}

/** How often the invite list is re-read while the settings page is open. */
const POLL_MS = 30000;

/** The roles an invite may carry. The contract never issues an owner invite. */
const INVITE_ROLES: InviteRole[] = ['admin', 'member', 'guest', 'viewer'];

/** The roles a member who is not an admin may invite at. */
const MEMBER_INVITE_ROLES: InviteRole[] = ['member', 'guest', 'viewer'];

/** The column layout the header and every row share. */
const COLUMNS =
  'grid grid-cols-[minmax(0,1fr)_5rem_auto_auto] items-center gap-3 px-3';

/** How an expiry reads in the list. */
const expiryLabel = (value: string): string => {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? '-' : parsed.toLocaleDateString();
};

/** The outstanding invites with a revoke on each, which only an admin reads. */
const PendingInvites: React.FC<InvitesSectionProps> = ({ workspace }) => {
  const auth = useQueryAuth();
  const queryKey = invitesKey(workspace.id);

  const { data, error, isLoading } = usePolledQuery(
    ({ signal }) => listInvites(workspace.id, signal),
    { parse: InviteReadArraySchema, intervalMs: POLL_MS, queryKey, auth }
  );

  const { mutate: revoke, error: revokeError } = useMutationWithRefetch(
    (inviteId: string) => revokeInvite(workspace.id, inviteId),
    [queryKey, memberDirectoryKey(workspace.id)]
  );

  return (
    <>
      {error !== null && (
        <ErrorAlert
          message={errorMessage(error, 'Could not load the invites.')}
        />
      )}
      {revokeError !== null && (
        <ErrorAlert
          message={errorMessage(revokeError, 'Could not revoke that invite.')}
        />
      )}
      {isLoading || data === null ? (
        <Spinner label="Loading invites" />
      ) : data.length === 0 ? (
        <p className="text-sm text-text-muted">
          There are no outstanding invites.
        </p>
      ) : (
        <div className="rounded-md border border-line">
          <div
            className={`${COLUMNS} h-8 border-b border-line bg-surface text-xs font-medium text-text-muted`}
          >
            <span>Email</span>
            <span>Role</span>
            <span>Status</span>
            <span className="sr-only">Actions</span>
          </div>
          <ul>
            {data.map((item) => (
              <li
                key={item.invite_id}
                className={`${COLUMNS} h-row border-b border-line transition-colors duration-100 last:border-b-0 hover:bg-surface`}
              >
                <span className="truncate text-sm font-medium">
                  {item.email}
                </span>
                <span className="text-xs text-text-muted">
                  {roleLabel(item.role)}
                </span>
                <span className="flex items-center gap-2">
                  <Badge tone="warning">Pending</Badge>
                  <span className="hidden text-xs text-text-faint sm:inline">
                    until {expiryLabel(item.expires_at)}
                  </span>
                </span>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    void revoke(item.invite_id).catch(() => undefined);
                  }}
                >
                  Revoke
                </Button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
};

/** Lists and creates invites, and shows a new one's token once. */
export const InvitesSection: React.FC<InvitesSectionProps> = ({
  workspace,
}) => {
  const queryKey = invitesKey(workspace.id);
  const manages = canManageMembers(workspace.role);
  const roles = manages ? INVITE_ROLES : MEMBER_INVITE_ROLES;
  const [email, setEmail] = useState('');
  const [role, setRole] = useState<InviteRole>('member');
  const [created, setCreated] = useState<InviteCreatedRead | null>(null);

  const {
    mutate: invite,
    isMutating,
    error: createError,
  } = useMutationWithRefetch(
    (body: { email: string; role: InviteRole }) =>
      createInvite(workspace.id, body),
    [queryKey, memberDirectoryKey(workspace.id)]
  );

  const canSubmit = email.trim() !== '' && !isMutating;

  const onSubmit = (event: React.FormEvent): void => {
    event.preventDefault();
    if (!canSubmit) return;
    void invite({ email: email.trim(), role })
      .then((result) => {
        setCreated(result);
        setEmail('');
        setRole('member');
      })
      .catch(() => undefined);
  };

  return (
    <section className="space-y-4">
      <div className="space-y-1">
        <h2 className="text-base font-semibold">Invites</h2>
        <p className="text-sm text-text-muted">
          {manages
            ? 'Invites waiting to be accepted, and a form to send another.'
            : 'Invite someone to this workspace as a member, a guest or a read-only viewer.'}
        </p>
      </div>

      {created !== null && (
        <OneTimeSecretNotice
          message={`Invite created for ${created.email}. This link is shown once, so copy it now and send it to them.`}
          values={[
            { value: inviteLink(created.token), copyLabel: 'Copy link' },
          ]}
          onDismiss={() => {
            setCreated(null);
          }}
        />
      )}

      <InviteLinkSection workspace={workspace} />

      {manages && <PendingInvites workspace={workspace} />}

      <form
        className="space-y-4 rounded-md border border-line p-4"
        onSubmit={onSubmit}
      >
        <h3 className="text-sm font-medium">Invite someone</h3>

        {createError !== null && (
          <ErrorAlert
            message={errorMessage(createError, 'Could not create the invite.')}
          />
        )}

        <div className="grid max-w-md gap-4 sm:grid-cols-[minmax(0,1fr)_8rem]">
          <Field
            id="invite-email"
            label="Email"
            type="email"
            value={email}
            autoComplete="off"
            onChange={(event) => {
              setEmail(event.target.value);
            }}
          />

          <SelectField
            id="invite-role"
            label="Role"
            value={role}
            onChange={(event) => {
              setRole(event.target.value as InviteRole);
            }}
          >
            {roles.map((item) => (
              <option key={item} value={item}>
                {roleLabel(item)}
              </option>
            ))}
          </SelectField>
        </div>

        <Button type="submit" variant="primary" disabled={!canSubmit}>
          {isMutating ? 'Sending' : 'Create invite'}
        </Button>
      </form>
    </section>
  );
};

export default InvitesSection;
