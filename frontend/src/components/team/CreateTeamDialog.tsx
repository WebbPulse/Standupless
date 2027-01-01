/**
 * The dialog that creates a team. The key prefix follows the name until the
 * person edits it, because a prefix derived from the name is almost always
 * what they would have typed, and it is checked with the same rule the API
 * applies so a bad prefix is caught before a request is spent.
 *
 * The create route takes no description, but the team's creator is made its
 * admin, so a description typed here is written with a follow-up update. If
 * that second write fails the team still exists and the dialog says so rather
 * than leaving the person unsure whether to try again.
 *
 * A team can start private, which the server allows on the Business plan only;
 * its refusal is shown as sent.
 *
 * A team can also start under a parent team, created nested in the one call so
 * it has the parent's statuses, labels, estimates and cycle settings from its
 * first moment. Teams nest one level, so the picker lists the hierarchy but
 * offers only top-level teams, and the estimate scale is left to the parent.
 *
 * A top-level team can instead copy another team's settings: its statuses,
 * labels, templates, estimates and cycle, triage, SLA, archive and close
 * rules, without its members or work. Copying and nesting are exclusive, so
 * the copy picker is disabled while a parent is picked.
 */

import type React from 'react';
import { useMemo, useState } from 'react';
import { invalidateQueries } from '@webbpulse/api-client/react';
import { PurchaseOnly } from '../billing/PurchaseOnly';
import { createTeam, updateTeam } from '../../api/teams';
import { useOffline } from '../../hooks/useOffline';
import { errorMessage, hasStatus, CONFLICT } from '../../lib/errors';
import { teamsKey } from '../../lib/queryKeys';
import { cn, Textarea } from '@webbpulse/ui';
import { teamTree } from '../../lib/teamOrder';
import { activeTeams } from '../../lib/teamRetirement';
import { keyPrefixFromName, validateKeyPrefix } from '../../lib/validation';
import {
  ESTIMATE_SCALES,
  validateTeamDescription,
  validateTeamName,
} from '../../lib/teamForm';
import type { EstimateScale, TeamRead } from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Button from '../ui/button';
import Dialog from '../ui/dialog';
import Field from '../ui/field';
import Checkbox from '../ui/checkbox';
import { Combobox, type ComboboxOption } from '../ui/combobox';
import Label from '../ui/label';
import { Popover } from '../ui/popover';
import { SelectField } from '../ui/select';

/** Props for CreateTeamDialog. */
export interface CreateTeamDialogProps {
  workspaceId: string;
  onClose: () => void;
  /**
   * Called with the new team once it exists, and a sentence to show when part
   * of the request did not land.
   */
  onCreated: (team: TeamRead, notice?: string) => void;
  /** The workspace's teams the caller can see, offered as parents and copy sources once retired ones are left out. */
  teams?: readonly TeamRead[];
  /** The parent team picked when the dialog opens, to create a sub-team of it. */
  initialParentTeamId?: string | null;
}

/** The picker value that stands for no team. */
const NO_TEAM = '__none__';

/** Props for TeamPicker. */
interface TeamPickerProps {
  id: string;
  label: string;
  noneLabel: string;
  placeholder: string;
  options: readonly ComboboxOption[];
  teams: readonly TeamRead[];
  value: string | null;
  onChange: (teamId: string | null) => void;
  disabled?: boolean;
}

/**
 * A chip that opens a filterable list of teams, with a first option for no
 * team at all. The parent and copy source pickers share it so they read the
 * same way.
 */
const TeamPicker: React.FC<TeamPickerProps> = ({
  id,
  label,
  noneLabel,
  placeholder,
  options,
  teams,
  value,
  onChange,
  disabled = false,
}) => {
  const picked = teams.find((team) => team.id === value);
  const shown =
    value === null ? noneLabel : (picked?.name ?? 'A team you cannot see');
  const choices: ComboboxOption[] = useMemo(
    () => [{ value: NO_TEAM, label: noneLabel }, ...options],
    [noneLabel, options]
  );
  return (
    <Popover
      label={label}
      contentClassName="w-64"
      trigger={(trigger) => (
        <button
          type="button"
          id={id}
          aria-label={`${label}: ${shown}`}
          {...trigger}
          disabled={disabled}
          className={cn(
            'inline-flex h-7 max-w-full items-center gap-1.5 truncate rounded-sm border border-line px-2 text-sm',
            'hover:border-line-strong hover:bg-raised',
            'disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:border-line disabled:hover:bg-transparent',
            value === null ? 'text-text-muted' : 'text-text'
          )}
        >
          {shown}
        </button>
      )}
    >
      {(close) => (
        <Combobox
          label={label}
          placeholder={placeholder}
          options={choices}
          selected={[value ?? NO_TEAM]}
          onSelect={(chosen) => {
            close();
            onChange(chosen === NO_TEAM ? null : chosen);
          }}
        />
      )}
    </Popover>
  );
};

/** A form for a team's name, key prefix, parent, description, estimate scale and privacy. */
export const CreateTeamDialog: React.FC<CreateTeamDialogProps> = ({
  workspaceId,
  onClose,
  onCreated,
  teams: given = [],
  initialParentTeamId = null,
}) => {
  const teams = useMemo(() => activeTeams(given), [given]);
  const [name, setName] = useState('');
  const [keyPrefix, setKeyPrefix] = useState('');
  const [prefixTouched, setPrefixTouched] = useState(false);
  const [description, setDescription] = useState('');
  const [estimateScale, setEstimateScale] = useState<EstimateScale>('off');
  const [isPrivate, setIsPrivate] = useState(false);
  const [parentTeamId, setParentTeamId] = useState<string | null>(
    initialParentTeamId
  );
  const [copyFromTeamId, setCopyFromTeamId] = useState<string | null>(null);
  const parent = teams.find((team) => team.id === parentTeamId);
  const copySource = teams.find((team) => team.id === copyFromTeamId);
  const copying = parentTeamId === null && copyFromTeamId !== null;
  const hierarchy: ComboboxOption[] = useMemo(
    () =>
      teamTree(teams).map(({ team, nested, parentName }) => ({
        value: team.id,
        label: team.name,
        detail: nested ? 'Sub-team' : team.key_prefix,
        keywords: [
          team.key_prefix,
          ...(parentName === undefined ? [] : [parentName]),
        ],
        indent: nested,
        disabled: nested,
      })),
    [teams]
  );
  const topLevel: ComboboxOption[] = useMemo(
    () =>
      teamTree(teams)
        .filter(({ nested }) => !nested)
        .map(({ team }) => ({
          value: team.id,
          label: team.name,
          detail: team.key_prefix,
          keywords: [team.key_prefix],
        })),
    [teams]
  );
  const subTeam = initialParentTeamId !== null;
  const [isSaving, setIsSaving] = useState(false);
  const offline = useOffline();
  const [error, setError] = useState<string | null>(null);

  const nameError = validateTeamName(name);
  const prefixError = validateKeyPrefix(keyPrefix);
  const descriptionError = validateTeamDescription(description);
  const canSubmit =
    name.trim() !== '' &&
    keyPrefix !== '' &&
    nameError === null &&
    prefixError === null &&
    descriptionError === null &&
    !isSaving &&
    !offline;

  const onSubmit = async (event: React.FormEvent): Promise<void> => {
    event.preventDefault();
    if (!canSubmit) return;
    setIsSaving(true);
    setError(null);
    let team: TeamRead;
    try {
      team = await createTeam(workspaceId, {
        name: name.trim(),
        key_prefix: keyPrefix,
        ...(parentTeamId !== null
          ? { parent_team_id: parentTeamId }
          : copying
            ? { copy_settings_from_team_id: copyFromTeamId }
            : { estimate_scale: estimateScale }),
        ...(isPrivate ? { private: true } : {}),
      });
    } catch (caught) {
      setIsSaving(false);
      setError(
        hasStatus(caught, CONFLICT)
          ? `Another team already uses ${keyPrefix}. Pick a different key.`
          : errorMessage(caught, 'Could not create the team.')
      );
      return;
    }
    if (description.trim() !== '') {
      try {
        team = await updateTeam(workspaceId, team.id, {
          description: description.trim(),
        });
      } catch {
        invalidateQueries(teamsKey(workspaceId));
        setIsSaving(false);
        onCreated(
          team,
          `${team.name} was created, but its description was not saved. Add it from the team's settings.`
        );
        return;
      }
    }
    invalidateQueries(teamsKey(workspaceId));
    setIsSaving(false);
    onCreated(team);
  };

  return (
    <Dialog
      open
      onClose={onClose}
      title={subTeam ? 'Create a sub-team' : 'Create a team'}
      description={
        parentTeamId === null
          ? 'Issues in a team take its key, so pick one that reads well in a sentence.'
          : `It starts with ${parent?.name ?? 'the parent'}'s statuses, labels, estimates and cycle settings.`
      }
    >
      <form
        className="space-y-4"
        noValidate
        onSubmit={(event) => {
          void onSubmit(event);
        }}
      >
        {error !== null && <ErrorAlert message={error} />}

        <div className="space-y-1">
          <Field
            id="create-team-name"
            label="Name"
            value={name}
            autoComplete="off"
            placeholder="Platform"
            aria-invalid={nameError === null ? undefined : true}
            onChange={(event) => {
              setName(event.target.value);
              if (!prefixTouched) {
                setKeyPrefix(keyPrefixFromName(event.target.value));
              }
            }}
          />
          {nameError !== null && (
            <p className="text-xs text-danger">{nameError}</p>
          )}
        </div>

        {(teams.length > 0 || parentTeamId !== null) && (
          <div className="space-y-1">
            <Label htmlFor="create-team-parent">Parent team</Label>
            <div>
              <TeamPicker
                id="create-team-parent"
                label="Parent team"
                noneLabel="No parent team"
                placeholder="Pick a parent team"
                options={hierarchy}
                teams={teams}
                value={parentTeamId}
                onChange={setParentTeamId}
              />
            </div>
            <p className="text-xs text-text-faint">
              Optional. Teams nest one level, so only top-level teams can be
              picked.
            </p>
          </div>
        )}

        {topLevel.length > 0 && (
          <div className="space-y-1">
            <Label htmlFor="create-team-copy">Copy settings from</Label>
            <div>
              <TeamPicker
                id="create-team-copy"
                label="Copy settings from"
                noneLabel="None"
                placeholder="Pick a team to copy"
                options={topLevel}
                teams={teams}
                value={copyFromTeamId}
                onChange={setCopyFromTeamId}
                disabled={parentTeamId !== null}
              />
            </div>
            <p className="text-xs text-text-faint">
              {parentTeamId === null
                ? 'Optional. Copies statuses, labels, templates, estimates and workflow settings, not members or issues.'
                : 'A sub-team takes its settings from its parent.'}
            </p>
          </div>
        )}

        <div className="grid gap-4 sm:grid-cols-2">
          <div className="space-y-1">
            <Field
              id="create-team-key"
              label="Key"
              value={keyPrefix}
              autoComplete="off"
              spellCheck={false}
              maxLength={6}
              className="font-mono"
              aria-describedby="create-team-key-help"
              aria-invalid={prefixError === null ? undefined : true}
              onChange={(event) => {
                setPrefixTouched(true);
                setKeyPrefix(event.target.value.toUpperCase().trim());
              }}
            />
            <p
              id="create-team-key-help"
              className={cn(
                'text-xs',
                prefixError === null ? 'text-text-faint' : 'text-danger'
              )}
            >
              {prefixError ??
                `2 to 6 characters, starting with a letter. Issues read like ${keyPrefix === '' ? 'ENG' : keyPrefix}-14. The key cannot change later.`}
            </p>
          </div>

          {parentTeamId === null && !copying ? (
            <SelectField
              id="create-team-estimates"
              label="Estimates"
              value={estimateScale}
              onChange={(event) => {
                setEstimateScale(event.target.value as EstimateScale);
              }}
            >
              {ESTIMATE_SCALES.map((scale) => (
                <option key={scale.value} value={scale.value}>
                  {scale.label}
                </option>
              ))}
            </SelectField>
          ) : (
            <div className="space-y-1">
              <p className="text-sm font-medium">Estimates</p>
              <p className="text-xs text-text-faint">
                {copying
                  ? `Copied from ${copySource?.name ?? 'the source team'}.`
                  : `Inherited from ${parent?.name ?? 'the parent team'}.`}
              </p>
            </div>
          )}
        </div>

        <div className="space-y-1">
          <Label htmlFor="create-team-description">
            Description (optional)
          </Label>
          <Textarea
            id="create-team-description"
            rows={3}
            value={description}
            placeholder="What this team works on"
            onChange={(event) => {
              setDescription(event.target.value);
            }}
          />
          {descriptionError !== null && (
            <p className="text-xs text-danger">{descriptionError}</p>
          )}
        </div>

        <div className="space-y-1">
          <Checkbox
            label="Private team"
            checked={isPrivate}
            aria-describedby="create-team-private-help"
            onChange={(event) => {
              setIsPrivate(event.target.checked);
            }}
          />
          <p id="create-team-private-help" className="text-xs text-text-faint">
            Only members can see a private team and its issues, and people join
            by invite.
            <PurchaseOnly> Needs the Business plan.</PurchaseOnly>
          </p>
        </div>

        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" disabled={!canSubmit}>
            {isSaving
              ? 'Creating'
              : subTeam
                ? 'Create sub-team'
                : 'Create team'}
          </Button>
        </div>
      </form>
    </Dialog>
  );
};

export default CreateTeamDialog;
