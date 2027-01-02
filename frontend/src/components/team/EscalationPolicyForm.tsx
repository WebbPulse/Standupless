/**
 * The form an escalation policy is created and edited in: its name, its steps
 * and how many times they repeat. Each step notifies on-call schedules of the
 * team or people in it, then waits for an acknowledgement before the next.
 */

import type React from 'react';
import { useState } from 'react';
import { LuTrash2, LuX } from 'react-icons/lu';
import { Input } from '@webbpulse/ui';
import { errorMessage } from '../../lib/errors';
import { memberName } from '../../lib/memberDirectory';
import type {
  EscalationPolicyBody,
  EscalationPolicyRead,
  EscalationStep,
  EscalationTarget,
  OncallScheduleRead,
  TeamMemberRead,
} from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Button, { IconButton } from '../ui/button';
import { Select } from '../ui/select';

/** The most steps one policy may hold. */
const MAX_STEPS = 20;

/** The most targets one step may notify. */
const MAX_TARGETS = 10;

/** The most extra passes a policy may run. */
const MAX_REPEAT = 9;

/** The longest a step may wait, in minutes. */
const MAX_DELAY = 1440;

/** The form's working copy of one step. */
interface StepDraft {
  key: number;
  targets: EscalationTarget[];
  delay: string;
}

/** The form's working copy of one policy. */
interface PolicyDraft {
  name: string;
  description: string;
  steps: StepDraft[];
  repeat: string;
  nextKey: number;
}

/** Props for EscalationPolicyForm. */
export interface EscalationPolicyFormProps {
  /** The stored policy to edit, or null to start a new one. */
  policy: EscalationPolicyRead | null;
  schedules: readonly OncallScheduleRead[];
  members: readonly TeamMemberRead[];
  /** The name a target reads as. */
  targetLabel: (target: EscalationTarget) => string;
  onSubmit: (body: EscalationPolicyBody) => Promise<unknown>;
  onCancel: () => void;
}

/**
 * The draft a policy opens into, or a new one with a single empty step.
 *
 * @param policy - The stored policy, or null.
 * @returns The draft.
 */
const draftOf = (policy: EscalationPolicyRead | null): PolicyDraft => {
  const stored: readonly EscalationStep[] = policy?.steps ?? [
    { targets: [], delay_minutes: 30 },
  ];
  return {
    name: policy?.name ?? '',
    description: policy?.description ?? '',
    steps: stored.map((step, index) => ({
      key: index,
      targets: step.targets,
      delay: String(step.delay_minutes),
    })),
    repeat: String(policy?.repeat ?? 0),
    nextKey: stored.length,
  };
};

/**
 * Whether a field holds a whole number inside a range.
 *
 * @param value - The field's text.
 * @param min - The lowest number allowed.
 * @param max - The highest number allowed.
 * @returns True when it does.
 */
const inRange = (value: string, min: number, max: number): boolean =>
  /^\d+$/.test(value) && Number(value) >= min && Number(value) <= max;

/**
 * Whether two targets name the same schedule or person.
 *
 * @param left - One target.
 * @param right - The other.
 * @returns True when they match.
 */
const sameTarget = (left: EscalationTarget, right: EscalationTarget): boolean =>
  left.kind === right.kind && left.id === right.id;

/** Props for StepFields. */
interface StepFieldsProps {
  index: number;
  step: StepDraft;
  options: readonly EscalationTarget[];
  targetLabel: (target: EscalationTarget) => string;
  onChange: (change: Partial<StepDraft>) => void;
  /** Removes the step, or undefined when it is the only one. */
  onRemove: (() => void) | undefined;
}

/**
 * One step: whom it notifies and how long it waits.
 *
 * @param props - The step draft, the targets to choose from and the handlers.
 * @returns The step's fields.
 */
const StepFields: React.FC<StepFieldsProps> = ({
  index,
  step,
  options,
  targetLabel,
  onChange,
  onRemove,
}) => {
  const title = `Step ${String(index + 1)}`;
  const addable = options.filter(
    (option) => !step.targets.some((target) => sameTarget(target, option))
  );
  const schedules = addable.filter((option) => option.kind === 'schedule');
  const people = addable.filter((option) => option.kind === 'user');
  const optionRows = (
    rows: readonly EscalationTarget[]
  ): React.ReactElement[] =>
    rows.map((option) => (
      <option key={option.id} value={`${option.kind}:${option.id}`}>
        {targetLabel(option)}
      </option>
    ));

  return (
    <fieldset
      aria-label={title}
      className="space-y-2 rounded-md border border-line p-3"
    >
      <div className="flex items-center justify-between gap-2">
        <legend className="text-sm font-medium text-text">{title}</legend>
        {onRemove !== undefined && (
          <IconButton size="sm" label={`Remove ${title}`} onClick={onRemove}>
            <LuTrash2 className="h-3.5 w-3.5" />
          </IconButton>
        )}
      </div>
      {step.targets.length === 0 ? (
        <p className="text-xs text-text-muted">
          Choose at least one schedule or person to notify.
        </p>
      ) : (
        <ul aria-label={`${title} notifies`} className="flex flex-wrap gap-1">
          {step.targets.map((target) => (
            <li
              key={`${target.kind}:${target.id}`}
              className="flex items-center gap-1 rounded-sm bg-raised px-1.5 py-0.5 text-xs text-text"
            >
              <span>{targetLabel(target)}</span>
              <IconButton
                size="sm"
                label={`Remove ${targetLabel(target)} from ${title}`}
                onClick={() => {
                  onChange({
                    targets: step.targets.filter(
                      (held) => !sameTarget(held, target)
                    ),
                  });
                }}
              >
                <LuX className="h-3 w-3" />
              </IconButton>
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-xs text-text-muted">
          Notify
          <Select
            aria-label={`Add who ${title} notifies`}
            className="w-56"
            value=""
            disabled={
              addable.length === 0 || step.targets.length >= MAX_TARGETS
            }
            onChange={(event) => {
              const added = addable.find(
                (option) => `${option.kind}:${option.id}` === event.target.value
              );
              if (added === undefined) return;
              onChange({ targets: [...step.targets, added] });
            }}
          >
            <option value="">Add a schedule or person</option>
            {schedules.length > 0 && (
              <optgroup label="On-call schedules">
                {optionRows(schedules)}
              </optgroup>
            )}
            {people.length > 0 && (
              <optgroup label="People">{optionRows(people)}</optgroup>
            )}
          </Select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-text-muted">
          Minutes to wait
          <Input
            type="number"
            min={1}
            max={MAX_DELAY}
            className="w-24"
            value={step.delay}
            onChange={(event) => {
              onChange({ delay: event.target.value });
            }}
          />
        </label>
      </div>
    </fieldset>
  );
};

/**
 * Creates or edits an escalation policy; Escape cancels. A refused save keeps
 * the draft and shows why.
 *
 * @param props - The policy, the targets to choose from and the handlers.
 * @returns The form.
 */
export const EscalationPolicyForm: React.FC<EscalationPolicyFormProps> = ({
  policy,
  schedules,
  members,
  targetLabel,
  onSubmit,
  onCancel,
}) => {
  const [draft, setDraft] = useState<PolicyDraft>(() => draftOf(policy));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const submitLabel = policy === null ? 'Create policy' : 'Save policy';
  const options: EscalationTarget[] = [
    ...schedules.map((row) => ({ kind: 'schedule' as const, id: row.id })),
    ...[...members]
      .sort((a, b) => memberName(a).localeCompare(memberName(b)))
      .map((member) => ({ kind: 'user' as const, id: member.user_id })),
  ];

  const valid =
    draft.name.trim() !== '' &&
    inRange(draft.repeat, 0, MAX_REPEAT) &&
    draft.steps.every(
      (step) => step.targets.length > 0 && inRange(step.delay, 1, MAX_DELAY)
    );

  const setStep = (key: number, change: Partial<StepDraft>): void => {
    setDraft((held) => ({
      ...held,
      steps: held.steps.map((step) =>
        step.key === key ? { ...step, ...change } : step
      ),
    }));
  };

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
          name: draft.name.trim(),
          description: draft.description.trim(),
          steps: draft.steps.map((step) => ({
            targets: step.targets,
            delay_minutes: Number(step.delay),
          })),
          repeat: Number(draft.repeat),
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
          message={errorMessage(error, 'Could not save that policy.')}
        />
      )}
      <div className="flex flex-wrap gap-3">
        <label className="flex flex-col gap-1 text-xs text-text-muted">
          Policy name
          <Input
            className="w-56"
            value={draft.name}
            maxLength={120}
            onChange={(event) => {
              setDraft((held) => ({ ...held, name: event.target.value }));
            }}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-text-muted">
          Times to repeat
          <Input
            type="number"
            min={0}
            max={MAX_REPEAT}
            className="w-24"
            value={draft.repeat}
            onChange={(event) => {
              setDraft((held) => ({ ...held, repeat: event.target.value }));
            }}
          />
        </label>
      </div>
      <label className="flex flex-col gap-1 text-xs text-text-muted">
        Description
        <Input
          value={draft.description}
          maxLength={2000}
          onChange={(event) => {
            setDraft((held) => ({ ...held, description: event.target.value }));
          }}
        />
      </label>
      {draft.steps.map((step, index) => (
        <StepFields
          key={step.key}
          index={index}
          step={step}
          options={options}
          targetLabel={targetLabel}
          onChange={(change) => {
            setStep(step.key, change);
          }}
          onRemove={
            draft.steps.length === 1
              ? undefined
              : () => {
                  setDraft((held) => ({
                    ...held,
                    steps: held.steps.filter((row) => row.key !== step.key),
                  }));
                }
          }
        />
      ))}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          variant="ghost"
          disabled={draft.steps.length >= MAX_STEPS}
          onClick={() => {
            setDraft((held) => ({
              ...held,
              steps: [
                ...held.steps,
                { key: held.nextKey, targets: [], delay: '30' },
              ],
              nextKey: held.nextKey + 1,
            }));
          }}
        >
          Add step
        </Button>
        <span className="flex-1" />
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

export default EscalationPolicyForm;
