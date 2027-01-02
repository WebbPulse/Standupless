/**
 * The form an alert integration is created and edited in: its name, the
 * escalation policy it starts by default, and a policy for any severity that
 * needs a different one.
 */

import type React from 'react';
import { useState } from 'react';
import { Input } from '@webbpulse/ui';
import { SEVERITY_LABELS } from '../../lib/alertSeverity';
import { errorMessage } from '../../lib/errors';
import {
  ALERT_SEVERITIES,
  type AlertIntegrationBody,
  type AlertIntegrationRead,
  type AlertSeverity,
  type EscalationPolicyRead,
} from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Button from '../ui/button';
import { Select } from '../ui/select';

/** The policy each severity starts, or an empty string for the default one. */
type SeverityPolicies = Record<AlertSeverity, string>;

/** Props for AlertIntegrationForm. */
export interface AlertIntegrationFormProps {
  /** The stored integration to edit, or null to start a new one. */
  integration: AlertIntegrationRead | null;
  policies: readonly EscalationPolicyRead[];
  onSubmit: (body: AlertIntegrationBody) => Promise<unknown>;
  onCancel: () => void;
}

/**
 * The policy each severity of a stored integration starts.
 *
 * @param integration - The stored integration, or null.
 * @returns A policy id by severity, empty where the default applies.
 */
const severityPoliciesOf = (
  integration: AlertIntegrationRead | null
): SeverityPolicies => {
  const routeFor = (severity: AlertSeverity): string =>
    integration?.routes.find((route) => route.severities.includes(severity))
      ?.policy_id ?? '';
  return {
    critical: routeFor('critical'),
    error: routeFor('error'),
    warning: routeFor('warning'),
    info: routeFor('info'),
  };
};

/**
 * Creates or edits an alert integration; Escape cancels. A refused save keeps
 * the draft and shows why. A policy that was deleted has to be chosen again.
 *
 * @param props - The integration, the policies to choose from and the handlers.
 * @returns The form.
 */
export const AlertIntegrationForm: React.FC<AlertIntegrationFormProps> = ({
  integration,
  policies,
  onSubmit,
  onCancel,
}) => {
  const [name, setName] = useState(integration?.name ?? '');
  const [defaultPolicy, setDefaultPolicy] = useState(
    integration?.default_policy_id ?? policies[0]?.id ?? ''
  );
  const [severityPolicies, setSeverityPolicies] = useState<SeverityPolicies>(
    () => severityPoliciesOf(integration)
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const submitLabel =
    integration === null ? 'Create integration' : 'Save integration';

  const known = (policyId: string): boolean =>
    policies.some((policy) => policy.id === policyId);
  const valid =
    name.trim() !== '' &&
    known(defaultPolicy) &&
    ALERT_SEVERITIES.every(
      (severity) =>
        severityPolicies[severity] === '' || known(severityPolicies[severity])
    );

  const policyOptions = (selected: string): React.ReactElement => (
    <>
      {selected !== '' && !known(selected) && (
        <option value={selected}>Deleted policy</option>
      )}
      {policies.map((policy) => (
        <option key={policy.id} value={policy.id}>
          {policy.name}
        </option>
      ))}
    </>
  );

  return (
    <form
      aria-label={submitLabel}
      className="space-y-3"
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault();
          onCancel();
        }
      }}
      onSubmit={(event) => {
        event.preventDefault();
        if (!valid || saving) return;
        setSaving(true);
        setError(null);
        onSubmit({
          name: name.trim(),
          default_policy_id: defaultPolicy,
          routes: ALERT_SEVERITIES.filter(
            (severity) => severityPolicies[severity] !== ''
          ).map((severity) => ({
            severities: [severity],
            policy_id: severityPolicies[severity],
          })),
        })
          .catch((failure: unknown) => {
            setError(failure);
          })
          .finally(() => {
            setSaving(false);
          });
      }}
    >
      {error !== null && (
        <ErrorAlert
          message={errorMessage(error, 'Could not save that integration.')}
        />
      )}
      <div className="flex flex-wrap gap-3">
        <label className="flex flex-col gap-1 text-xs text-text-muted">
          Integration name
          <Input
            className="w-56"
            value={name}
            maxLength={120}
            onChange={(event) => {
              setName(event.target.value);
            }}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-text-muted">
          Default policy
          <Select
            className="w-56"
            value={defaultPolicy}
            onChange={(event) => {
              setDefaultPolicy(event.target.value);
            }}
          >
            {policyOptions(defaultPolicy)}
          </Select>
        </label>
      </div>
      <fieldset className="space-y-2">
        <legend className="text-xs text-text-muted">
          Use a different policy for a severity
        </legend>
        <div className="flex flex-wrap gap-3">
          {ALERT_SEVERITIES.map((severity) => (
            <label
              key={severity}
              className="flex flex-col gap-1 text-xs text-text-muted"
            >
              {SEVERITY_LABELS[severity]}
              <Select
                className="w-44"
                value={severityPolicies[severity]}
                onChange={(event) => {
                  const { value } = event.target;
                  setSeverityPolicies((held) => ({
                    ...held,
                    [severity]: value,
                  }));
                }}
              >
                <option value="">Default policy</option>
                {policyOptions(severityPolicies[severity])}
              </Select>
            </label>
          ))}
        </div>
      </fieldset>
      <div className="flex justify-end gap-2">
        <Button size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button size="sm" type="submit" disabled={!valid || saving}>
          {submitLabel}
        </Button>
      </div>
    </form>
  );
};

export default AlertIntegrationForm;
