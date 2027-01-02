/**
 * A team's escalation policies: whom each step notifies and how long it waits
 * for an acknowledgement before the next. Alert integrations start a run of
 * one. Any team member keeps them, and a reader sees them without controls.
 */

import type React from 'react';
import { useState } from 'react';
import { LuPencil, LuTrash2 } from 'react-icons/lu';
import { useQueryAuth } from '@webbpulse/auth/react';
import {
  useMutationWithRefetch,
  usePolledQuery,
} from '@webbpulse/api-client/react';
import { TeamMemberReadArraySchema } from '../../api/derivedSchemas';
import {
  createEscalationPolicy,
  deleteEscalationPolicy,
  listEscalationPolicies,
  updateEscalationPolicy,
} from '../../api/escalation';
import { listOncallSchedules } from '../../api/oncall';
import {
  PolicyListReadSchema,
  ScheduleListReadSchema,
} from '../../api/schemas.generated';
import { listTeamMembers } from '../../api/teams';
import { errorMessage } from '../../lib/errors';
import { memberName } from '../../lib/memberDirectory';
import {
  escalationPoliciesKey,
  oncallSchedulesKey,
  teamMembersKey,
} from '../../lib/queryKeys';
import type {
  EscalationPolicyBody,
  EscalationPolicyRead,
  EscalationStep,
  EscalationTarget,
} from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Button, { IconButton } from '../ui/button';
import Spinner from '../ui/spinner';
import EscalationPolicyForm from './EscalationPolicyForm';

/** Props for EscalationPoliciesSection: which team, and whether the caller may edit. */
export interface EscalationPoliciesSectionProps {
  workspaceId: string;
  teamId: string;
  /** Whether the caller may keep the team's policies, as a team member. */
  canEdit: boolean;
}

/** How often the policies are re-read while the page is open. */
const POLL_MS = 60000;

/**
 * How many times a policy runs, in words.
 *
 * @param repeat - The extra passes after the first.
 * @returns The sentence.
 */
const repeatLabel = (repeat: number): string =>
  repeat === 0
    ? 'Runs once.'
    : repeat === 1
      ? 'Repeats once.'
      : `Repeats ${String(repeat)} times.`;

/**
 * How long a step waits, in words.
 *
 * @param minutes - The wait.
 * @returns The phrase.
 */
const waitLabel = (minutes: number): string =>
  minutes === 1 ? 'wait 1 minute' : `wait ${String(minutes)} minutes`;

/** One step as a policy's row shows it, numbered from one. */
interface NumberedStep extends EscalationStep {
  position: number;
}

/**
 * Numbers a policy's steps in the order they run.
 *
 * @param steps - The steps.
 * @returns Each step with its position, from one.
 */
const numbered = (steps: readonly EscalationStep[]): NumberedStep[] =>
  steps.map((step, index) => ({ ...step, position: index + 1 }));

/** Props for PolicyRow. */
interface PolicyRowProps {
  policy: EscalationPolicyRead;
  targetLabel: (target: EscalationTarget) => string;
  canEdit: boolean;
  onEdit: () => void;
  onDelete: () => void;
}

/**
 * One policy: its steps in order, with edit and delete for a member. Delete
 * asks first, because an alert integration still pointing at the policy would
 * notify nobody.
 *
 * @param props - The policy and its handlers.
 * @returns The row.
 */
const PolicyRow: React.FC<PolicyRowProps> = ({
  policy,
  targetLabel,
  canEdit,
  onEdit,
  onDelete,
}) => {
  const [confirming, setConfirming] = useState(false);
  return (
    <div className="space-y-2">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium break-words text-text">
            {policy.name}
          </p>
          {policy.description !== '' && (
            <p className="text-xs break-words text-text-muted">
              {policy.description}
            </p>
          )}
          <ol
            aria-label={`${policy.name} steps`}
            className="mt-1 space-y-0.5 text-xs text-text-muted"
          >
            {numbered(policy.steps).map((step) => (
              <li key={step.position}>
                {step.position}. Notify{' '}
                {step.targets.map(targetLabel).join(', ')}, then{' '}
                {waitLabel(step.delay_minutes)}
              </li>
            ))}
          </ol>
          <p className="mt-1 text-xs text-text-faint">
            {repeatLabel(policy.repeat)}
          </p>
        </div>
        {canEdit && !confirming && (
          <div className="flex items-center gap-0.5">
            <IconButton
              size="sm"
              label={`Edit ${policy.name} policy`}
              onClick={onEdit}
            >
              <LuPencil className="h-3.5 w-3.5" />
            </IconButton>
            <IconButton
              size="sm"
              label={`Delete ${policy.name} policy`}
              onClick={() => {
                setConfirming(true);
              }}
            >
              <LuTrash2 className="h-3.5 w-3.5" />
            </IconButton>
          </div>
        )}
      </div>
      {canEdit && confirming && (
        <div
          role="alertdialog"
          aria-label={`Delete the ${policy.name} policy?`}
          className="flex flex-wrap items-center gap-2"
        >
          <span className="text-xs text-text-muted">
            Delete this policy? Alerts sent to it will notify nobody.
          </span>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              setConfirming(false);
            }}
          >
            Cancel
          </Button>
          <Button
            size="sm"
            variant="danger"
            onClick={() => {
              setConfirming(false);
              onDelete();
            }}
          >
            Delete
          </Button>
        </div>
      )}
    </div>
  );
};

/**
 * Lists a team's escalation policies, with a form to add or change one.
 *
 * @param props - The team and whether the caller may edit.
 * @returns The section.
 */
export const EscalationPoliciesSection: React.FC<
  EscalationPoliciesSectionProps
> = ({ workspaceId, teamId, canEdit }) => {
  const auth = useQueryAuth();
  const [editing, setEditing] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [deleteError, setDeleteError] = useState<unknown>(null);
  const queryKey = escalationPoliciesKey(teamId);

  const { data, error, isLoading } = usePolledQuery(
    ({ signal }) => listEscalationPolicies(workspaceId, teamId, signal),
    { parse: PolicyListReadSchema, intervalMs: POLL_MS, queryKey, auth }
  );
  const { data: scheduleData } = usePolledQuery(
    ({ signal }) => listOncallSchedules(workspaceId, teamId, signal),
    {
      parse: ScheduleListReadSchema,
      intervalMs: POLL_MS,
      queryKey: oncallSchedulesKey(teamId),
      auth,
    }
  );
  const { data: memberData } = usePolledQuery(
    (context) => listTeamMembers(workspaceId, teamId, context),
    {
      parse: TeamMemberReadArraySchema,
      intervalMs: POLL_MS,
      queryKey: teamMembersKey(teamId),
      auth,
    }
  );

  const { mutate: create } = useMutationWithRefetch(
    (body: EscalationPolicyBody) =>
      createEscalationPolicy(workspaceId, teamId, body),
    queryKey
  );
  const { mutate: update } = useMutationWithRefetch(
    (change: { id: string; body: EscalationPolicyBody }) =>
      updateEscalationPolicy(workspaceId, teamId, change.id, change.body),
    queryKey
  );
  const { mutate: remove } = useMutationWithRefetch(
    (policyId: string) => deleteEscalationPolicy(workspaceId, teamId, policyId),
    queryKey
  );

  const targetLabel = (target: EscalationTarget): string => {
    if (target.kind === 'schedule') {
      if (scheduleData === null) return 'an on-call schedule';
      return (
        scheduleData.schedules.find((row) => row.id === target.id)?.name ??
        'a deleted schedule'
      );
    }
    if (memberData === null) return 'a person';
    const member = memberData.find((row) => row.user_id === target.id);
    return member === undefined
      ? 'someone outside this team'
      : memberName(member);
  };

  const policies = data?.escalation_policies ?? [];
  const formProps = {
    schedules: scheduleData?.schedules ?? [],
    members: memberData ?? [],
    targetLabel,
  };

  return (
    <section className="space-y-4">
      <div className="space-y-1">
        <h3 className="text-base font-semibold">Escalation policies</h3>
        <p className="text-sm text-text-muted">
          Who an alert notifies, and who is next when nobody acknowledges it in
          time.
        </p>
      </div>

      {error !== null && (
        <ErrorAlert
          message={errorMessage(
            error,
            'Could not load the escalation policies.'
          )}
        />
      )}
      {deleteError !== null && (
        <ErrorAlert
          message={errorMessage(deleteError, 'Could not delete that policy.')}
        />
      )}

      {isLoading || data === null ? (
        error === null ? (
          <Spinner label="Loading escalation policies" />
        ) : null
      ) : (
        <>
          {policies.length === 0 && !creating && (
            <p className="text-sm text-text-muted">
              No escalation policies yet.
            </p>
          )}
          {policies.length > 0 && (
            <ul
              aria-label="Escalation policies"
              className="divide-y divide-line rounded-md border border-line"
            >
              {policies.map((policy) => (
                <li key={policy.id} className="p-3">
                  {canEdit && editing === policy.id ? (
                    <EscalationPolicyForm
                      {...formProps}
                      policy={policy}
                      onCancel={() => {
                        setEditing(null);
                      }}
                      onSubmit={(body) =>
                        update({ id: policy.id, body }).then(() => {
                          setEditing(null);
                        })
                      }
                    />
                  ) : (
                    <PolicyRow
                      policy={policy}
                      targetLabel={targetLabel}
                      canEdit={canEdit}
                      onEdit={() => {
                        setEditing(policy.id);
                      }}
                      onDelete={() => {
                        setDeleteError(null);
                        remove(policy.id).catch((failure: unknown) => {
                          setDeleteError(failure);
                        });
                      }}
                    />
                  )}
                </li>
              ))}
            </ul>
          )}
          {canEdit &&
            (creating ? (
              <EscalationPolicyForm
                {...formProps}
                policy={null}
                onCancel={() => {
                  setCreating(false);
                }}
                onSubmit={(body) =>
                  create(body).then(() => {
                    setCreating(false);
                  })
                }
              />
            ) : (
              <Button
                size="sm"
                onClick={() => {
                  setCreating(true);
                }}
              >
                New policy
              </Button>
            ))}
        </>
      )}
    </section>
  );
};

export default EscalationPoliciesSection;
