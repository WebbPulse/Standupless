/**
 * The team's required fields: what every issue outside triage must have.
 *
 * Off by default. Each checkbox saves as it changes, like the sync switches
 * beside it, and the server keeps the list in one order whatever order it was
 * ticked in. Issues in triage are exempt, so intake never stops; the rule bites
 * when an issue is created elsewhere, accepted out of triage, or edited to
 * clear a field it already has. The team row is re-read through the teams list
 * key, which is where the page reads it from.
 */

import type React from 'react';
import { useState } from 'react';
import { invalidateQueries } from '@webbpulse/api-client/react';
import { updateTeam } from '../../api/teams';
import { errorMessage } from '../../lib/errors';
import { teamsKey } from '../../lib/queryKeys';
import {
  REQUIRED_FIELD_LABELS,
  REQUIRED_ISSUE_FIELDS,
  toggleRequired,
} from '../../lib/requiredFields';
import type { RequiredIssueField, TeamRead } from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Checkbox from '../ui/checkbox';

/** Props for RequiredFieldsSection. */
export interface RequiredFieldsSectionProps {
  workspaceId: string;
  team: TeamRead;
  /** Whether the caller administers the team. */
  canEdit: boolean;
}

/** Shows and edits the fields this team requires outside triage. */
export const RequiredFieldsSection: React.FC<RequiredFieldsSectionProps> = ({
  workspaceId,
  team,
  canEdit,
}) => {
  const stored = team.required_fields ?? [];
  const [optimistic, setOptimistic] = useState<{
    value: RequiredIssueField[];
    over: readonly RequiredIssueField[];
  } | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const current =
    optimistic !== null && optimistic.over === stored
      ? optimistic.value
      : stored;

  const save = async (next: RequiredIssueField[]): Promise<void> => {
    setOptimistic({ value: next, over: stored });
    setSaving(true);
    setError(null);
    try {
      await updateTeam(workspaceId, team.id, { required_fields: next });
      invalidateQueries(teamsKey(workspaceId));
    } catch (caught) {
      setOptimistic(null);
      setError(caught);
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="space-y-4">
      <div className="space-y-1">
        <h3 className="text-base font-semibold">Required fields</h3>
        <p className="text-sm text-text-muted">
          Every issue outside triage must have these. Issues in triage are
          exempt, and an issue is refused when it is accepted, created outside
          triage or edited to clear one of them.
          {team.estimate_scale === 'off' &&
            ' Estimates are not required while estimates are off for this team.'}
        </p>
      </div>
      {error !== null && (
        <ErrorAlert
          message={errorMessage(error, 'Could not save the required fields.')}
        />
      )}
      <div className="space-y-2 rounded-md border border-line px-3 py-3">
        {REQUIRED_ISSUE_FIELDS.map((field) => (
          <Checkbox
            key={field}
            label={REQUIRED_FIELD_LABELS[field]}
            checked={current.includes(field)}
            disabled={!canEdit || saving}
            onChange={(event) => {
              void save(toggleRequired(current, field, event.target.checked));
            }}
          />
        ))}
      </div>
    </section>
  );
};

export default RequiredFieldsSection;
