/**
 * What a merge rule waits for before it moves an issue: the GitHub environment
 * whose deploy must finish, and the check that must pass. Both empty moves the
 * issue as soon as the pull request merges.
 */

import type React from 'react';
import { useState } from 'react';
import { Input } from '@webbpulse/ui';
import type { TransitionRead } from '../../types/Api';
import Button from '../ui/button';

/** The names a rule waits for, each empty for none. */
export interface TransitionWaitValue {
  environment: string;
  check: string;
}

/** Props for TransitionWaitInputs; `label` tells one rule's inputs from another's. */
export interface TransitionWaitInputsProps {
  label: string;
  value: TransitionWaitValue;
  disabled?: boolean;
  onChange: (value: TransitionWaitValue) => void;
}

/** The environment and check inputs, shared by a stored rule and a new one. */
export const TransitionWaitInputs: React.FC<TransitionWaitInputsProps> = ({
  label,
  value,
  disabled = false,
  onChange,
}) => (
  <>
    <Input
      aria-label={`${label}: wait for environment`}
      placeholder="Environment, such as production"
      className="w-56"
      maxLength={255}
      disabled={disabled}
      value={value.environment}
      onChange={(event) => {
        onChange({ ...value, environment: event.target.value });
      }}
    />
    <Input
      aria-label={`${label}: wait for check`}
      placeholder="Check, such as e2e (production)"
      className="w-56"
      maxLength={255}
      disabled={disabled}
      value={value.check}
      onChange={(event) => {
        onChange({ ...value, check: event.target.value });
      }}
    />
  </>
);

/** Props for TransitionWait: the stored rule, and how a change to it is saved. */
export interface TransitionWaitProps {
  rule: TransitionRead;
  label: string;
  canEdit: boolean;
  saving: boolean;
  onSave: (value: TransitionWaitValue) => void;
}

/** Shows what a stored merge rule waits for and lets an admin change it. */
export const TransitionWait: React.FC<TransitionWaitProps> = ({
  rule,
  label,
  canEdit,
  saving,
  onSave,
}) => {
  const environment = rule.wait_environment ?? '';
  const check = rule.wait_check ?? '';
  const [draft, setDraft] = useState<TransitionWaitValue | null>(null);
  const value = draft ?? { environment, check };
  const changed =
    value.environment.trim() !== environment || value.check.trim() !== check;

  if (!canEdit && environment === '' && check === '') {
    return null;
  }

  return (
    <form
      className="col-span-full flex flex-wrap items-center gap-2 pb-1"
      onSubmit={(event) => {
        event.preventDefault();
        onSave({
          environment: value.environment.trim(),
          check: value.check.trim(),
        });
      }}
    >
      <span className="text-xs text-text-muted">After</span>
      <TransitionWaitInputs
        label={label}
        value={value}
        disabled={!canEdit || saving}
        onChange={setDraft}
      />
      {canEdit && changed && (
        <Button type="submit" variant="secondary" size="sm" disabled={saving}>
          Save
        </Button>
      )}
    </form>
  );
};

export default TransitionWait;
