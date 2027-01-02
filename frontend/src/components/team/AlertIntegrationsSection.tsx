/**
 * A team's alert integrations: the named keys a monitoring service sends alerts
 * with, and the escalation policy each one starts. Create and rotate show the
 * key once. Any team member keeps them, and a reader sees them without controls.
 */

import type React from 'react';
import { useState } from 'react';
import { LuPencil, LuRefreshCw, LuTrash2 } from 'react-icons/lu';
import { useQueryAuth } from '@webbpulse/auth/react';
import {
  useMutationWithRefetch,
  usePolledQuery,
} from '@webbpulse/api-client/react';
import {
  createAlertIntegration,
  deleteAlertIntegration,
  listAlertIntegrations,
  rotateAlertIntegrationKey,
  updateAlertIntegration,
} from '../../api/alertIntegrations';
import { listEscalationPolicies } from '../../api/escalation';
import {
  IntegrationListReadSchema,
  PolicyListReadSchema,
} from '../../api/schemas.generated';
import { SEVERITY_LABELS } from '../../lib/alertSeverity';
import { errorMessage } from '../../lib/errors';
import {
  alertIntegrationsKey,
  escalationPoliciesKey,
} from '../../lib/queryKeys';
import type {
  AlertIntegrationBody,
  AlertIntegrationRead,
  AlertIntegrationWithSecret,
} from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Button, { IconButton } from '../ui/button';
import { OneTimeSecretNotice } from '../ui/one-time-secret';
import Spinner from '../ui/spinner';
import AlertIntegrationForm from './AlertIntegrationForm';

/** Props for AlertIntegrationsSection: which team, and whether the caller may edit. */
export interface AlertIntegrationsSectionProps {
  workspaceId: string;
  teamId: string;
  /** Whether the caller may keep the team's integrations, as a team member. */
  canEdit: boolean;
}

/** How often the integrations are re-read while the page is open. */
const POLL_MS = 60000;

/** What a row is asking the person to confirm. */
type Confirmation = 'rotate' | 'delete';

/** The question, and its button, for each confirmation. */
const CONFIRMATIONS: Readonly<
  Record<Confirmation, { question: string; action: string }>
> = {
  rotate: {
    question:
      'Replace this key? The old key stops working right away, and alerts sent with it are refused.',
    action: 'Rotate key',
  },
  delete: {
    question:
      'Delete this integration? Its key stops working right away. Alerts it already sent stay.',
    action: 'Delete',
  },
};

/** Props for IntegrationRow. */
interface IntegrationRowProps {
  integration: AlertIntegrationRead;
  policyName: (policyId: string) => string;
  canEdit: boolean;
  onEdit: () => void;
  onRotate: () => void;
  onDelete: () => void;
}

/**
 * One integration: the start of its key and the policies it starts, with edit,
 * rotate and delete for a member. Rotate and delete ask first, because both
 * stop the current key.
 *
 * @param props - The integration and its handlers.
 * @returns The row.
 */
const IntegrationRow: React.FC<IntegrationRowProps> = ({
  integration,
  policyName,
  canEdit,
  onEdit,
  onRotate,
  onDelete,
}) => {
  const [confirming, setConfirming] = useState<Confirmation | null>(null);
  return (
    <div className="space-y-2">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1 space-y-0.5 text-xs text-text-muted">
          <p className="text-sm font-medium break-words text-text">
            {integration.name}
          </p>
          <p>
            Key starts with{' '}
            <code className="font-mono">{integration.key_prefix}</code>
          </p>
          <p className="break-words">
            Default policy: {policyName(integration.default_policy_id)}
          </p>
          {integration.routes.map((route) => (
            <p key={route.severities.join()} className="break-words">
              {route.severities
                .map((severity) => SEVERITY_LABELS[severity])
                .join(', ')}
              : {policyName(route.policy_id)}
            </p>
          ))}
        </div>
        {canEdit && confirming === null && (
          <div className="flex items-center gap-0.5">
            <IconButton
              size="sm"
              label={`Edit ${integration.name} integration`}
              onClick={onEdit}
            >
              <LuPencil className="h-3.5 w-3.5" />
            </IconButton>
            <IconButton
              size="sm"
              label={`Rotate the ${integration.name} key`}
              onClick={() => {
                setConfirming('rotate');
              }}
            >
              <LuRefreshCw className="h-3.5 w-3.5" />
            </IconButton>
            <IconButton
              size="sm"
              label={`Delete ${integration.name} integration`}
              onClick={() => {
                setConfirming('delete');
              }}
            >
              <LuTrash2 className="h-3.5 w-3.5" />
            </IconButton>
          </div>
        )}
      </div>
      {canEdit && confirming !== null && (
        <div
          role="alertdialog"
          aria-label={`${CONFIRMATIONS[confirming].action}: ${integration.name}`}
          className="flex flex-wrap items-center gap-2"
        >
          <span className="text-xs text-text-muted">
            {CONFIRMATIONS[confirming].question}
          </span>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              setConfirming(null);
            }}
          >
            Cancel
          </Button>
          <Button
            size="sm"
            variant="danger"
            onClick={() => {
              setConfirming(null);
              if (confirming === 'rotate') onRotate();
              else onDelete();
            }}
          >
            {CONFIRMATIONS[confirming].action}
          </Button>
        </div>
      )}
    </div>
  );
};

/**
 * Lists a team's alert integrations, with a form to add or change one and the
 * one time a new key is shown.
 *
 * @param props - The team and whether the caller may edit.
 * @returns The section.
 */
export const AlertIntegrationsSection: React.FC<
  AlertIntegrationsSectionProps
> = ({ workspaceId, teamId, canEdit }) => {
  const auth = useQueryAuth();
  const [editing, setEditing] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [minted, setMinted] = useState<AlertIntegrationWithSecret | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const queryKey = alertIntegrationsKey(teamId);

  const { data, error, isLoading } = usePolledQuery(
    ({ signal }) => listAlertIntegrations(workspaceId, teamId, signal),
    { parse: IntegrationListReadSchema, intervalMs: POLL_MS, queryKey, auth }
  );
  const { data: policyData, error: policyError } = usePolledQuery(
    ({ signal }) => listEscalationPolicies(workspaceId, teamId, signal),
    {
      parse: PolicyListReadSchema,
      intervalMs: POLL_MS,
      queryKey: escalationPoliciesKey(teamId),
      auth,
    }
  );

  const { mutate: create } = useMutationWithRefetch(
    (body: AlertIntegrationBody) =>
      createAlertIntegration(workspaceId, teamId, body),
    queryKey
  );
  const { mutate: update } = useMutationWithRefetch(
    (change: { id: string; body: AlertIntegrationBody }) =>
      updateAlertIntegration(workspaceId, teamId, change.id, change.body),
    queryKey
  );
  const { mutate: rotate } = useMutationWithRefetch(
    (integrationId: string) =>
      rotateAlertIntegrationKey(workspaceId, teamId, integrationId),
    queryKey
  );
  const { mutate: remove } = useMutationWithRefetch(
    (integrationId: string) =>
      deleteAlertIntegration(workspaceId, teamId, integrationId),
    queryKey
  );

  const policies = policyData?.escalation_policies ?? [];
  const policyName = (policyId: string): string =>
    policyData === null
      ? 'Loading'
      : (policies.find((policy) => policy.id === policyId)?.name ??
        'Deleted policy, so these alerts notify nobody');

  const integrations = data?.integrations ?? [];

  return (
    <section className="space-y-4">
      <div className="space-y-1">
        <h3 className="text-base font-semibold">Alert integrations</h3>
        <p className="text-sm text-text-muted">
          A key that lets a monitoring service send this team alerts, and the
          escalation policy each alert starts.
        </p>
      </div>

      {error !== null && (
        <ErrorAlert
          message={errorMessage(
            error,
            'Could not load the alert integrations.'
          )}
        />
      )}
      {policyError !== null && (
        <ErrorAlert
          message={errorMessage(
            policyError,
            'Could not load the escalation policies.'
          )}
        />
      )}
      {actionError !== null && <ErrorAlert message={actionError} />}

      {canEdit && minted !== null && (
        <OneTimeSecretNotice
          message={`This is the only time the key for ${minted.name} is shown. Copy it now and paste it into your monitoring service. If you lose it, rotate the key to get a new one.`}
          values={[{ value: minted.secret, copyLabel: 'Copy key' }]}
          onDismiss={() => {
            setMinted(null);
          }}
        />
      )}

      {isLoading || data === null ? (
        error === null ? (
          <Spinner label="Loading alert integrations" />
        ) : null
      ) : (
        <>
          {integrations.length === 0 && !creating && (
            <p className="text-sm text-text-muted">
              No alert integrations yet.
            </p>
          )}
          {integrations.length > 0 && (
            <ul
              aria-label="Alert integrations"
              className="divide-y divide-line rounded-md border border-line"
            >
              {integrations.map((integration) => (
                <li key={integration.integration_id} className="p-3">
                  {canEdit &&
                  policyData !== null &&
                  editing === integration.integration_id ? (
                    <AlertIntegrationForm
                      integration={integration}
                      policies={policies}
                      onCancel={() => {
                        setEditing(null);
                      }}
                      onSubmit={(body) =>
                        update({ id: integration.integration_id, body }).then(
                          () => {
                            setEditing(null);
                          }
                        )
                      }
                    />
                  ) : (
                    <IntegrationRow
                      integration={integration}
                      policyName={policyName}
                      canEdit={canEdit}
                      onEdit={() => {
                        setEditing(integration.integration_id);
                      }}
                      onRotate={() => {
                        setActionError(null);
                        setMinted(null);
                        rotate(integration.integration_id)
                          .then(setMinted)
                          .catch((failure: unknown) => {
                            setActionError(
                              errorMessage(
                                failure,
                                'Could not rotate that key.'
                              )
                            );
                          });
                      }}
                      onDelete={() => {
                        setActionError(null);
                        remove(integration.integration_id)
                          .then(() => {
                            setMinted((held) =>
                              held?.integration_id ===
                              integration.integration_id
                                ? null
                                : held
                            );
                          })
                          .catch((failure: unknown) => {
                            setActionError(
                              errorMessage(
                                failure,
                                'Could not delete that integration.'
                              )
                            );
                          });
                      }}
                    />
                  )}
                </li>
              ))}
            </ul>
          )}
          {canEdit &&
            policyData !== null &&
            (policies.length === 0 ? (
              <p className="text-sm text-text-muted">
                Add an escalation policy first. Each integration needs one to
                know who to notify.
              </p>
            ) : creating ? (
              <AlertIntegrationForm
                integration={null}
                policies={policies}
                onCancel={() => {
                  setCreating(false);
                }}
                onSubmit={(body) =>
                  create(body).then((created) => {
                    setMinted(created);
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
                New integration
              </Button>
            ))}
        </>
      )}
    </section>
  );
};

export default AlertIntegrationsSection;
