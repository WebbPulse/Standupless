/**
 * A team's on-call schedules: each one's next 14 days as a timeline of its
 * layers, its overrides and who is actually on call, with forms to create and
 * edit schedules, their layers and their overrides. Any team member keeps them.
 *
 * Layers rise in priority in the order listed, so the last layer that covers
 * an hour decides it, and an override beats every layer. Editing an override
 * saves the new window first and then removes the old one, so the schedule is
 * never left without the cover the override gave.
 */

import type React from 'react';
import { useId, useMemo, useState } from 'react';
import { LuPencil, LuTrash2, LuX } from 'react-icons/lu';
import { useQueryAuth } from '@webbpulse/auth/react';
import {
  usePolledQuery,
  useMutationWithRefetch,
} from '@webbpulse/api-client/react';
import {
  createOncallOverride,
  createOncallSchedule,
  deleteOncallOverride,
  deleteOncallSchedule,
  getOncallTimeline,
  listOncallOverrides,
  listOncallSchedules,
  updateOncallSchedule,
} from '../../api/oncall';
import { listTeamMembers } from '../../api/teams';
import { errorMessage } from '../../lib/errors';
import {
  fromLocalInput,
  timelineWindow,
  toLocalDay,
  toLocalInput,
} from '../../lib/oncallTimeline';
import {
  oncallOverridesKey,
  oncallSchedulesKey,
  oncallTimelineKey,
  teamMembersKey,
} from '../../lib/queryKeys';
import type {
  OncallLayerBody,
  OncallLayerRead,
  OncallOverrideCreate,
  OncallOverrideRead,
  OncallScheduleRead,
  OncallScheduleUpdate,
  TeamMemberRead,
} from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Button, { IconButton } from '../ui/button';
import { Input } from '@webbpulse/ui';
import { Select } from '../ui/select';
import Spinner from '../ui/spinner';
import OncallTimeline from './OncallTimeline';
import { TeamMemberReadArraySchema } from '../../api/derivedSchemas';
import {
  OverrideListReadSchema,
  ScheduleListReadSchema,
  TimelineReadSchema,
} from '../../api/schemas.generated';

/** Props for OncallSection: which team, and whether the caller may edit. */
export interface OncallSectionProps {
  workspaceId: string;
  teamId: string;
  /** Whether the caller may keep the team's schedules, as a team member. */
  canEdit: boolean;
}

/** How often the schedules and the timeline are re-read while the page is open. */
const POLL_MS = 60000;

const WEEKDAY_SHORT = [
  'Mon',
  'Tue',
  'Wed',
  'Thu',
  'Fri',
  'Sat',
  'Sun',
] as const;

/** The form's working copy of one layer. */
interface LayerDraft {
  key: string;
  layerId: string | null;
  name: string;
  participants: string[];
  rotationDays: number;
  handoffTime: string;
  startsOn: string;
  restricted: boolean;
  weekdays: number[];
  restrictionStart: string;
  restrictionEnd: string;
}

/** The form's working copy of one schedule. */
interface ScheduleDraft {
  name: string;
  description: string;
  timezone: string;
  layers: LayerDraft[];
}

/** The form's working copy of one override. */
interface OverrideDraft {
  userId: string;
  startsAt: string;
  endsAt: string;
}

let draftKeys = 0;

/**
 * A key unique to this page load, for a layer the server has not named yet.
 *
 * @returns The key.
 */
const nextDraftKey = (): string => {
  draftKeys += 1;
  return `draft-${String(draftKeys)}`;
};

/**
 * Every timezone the browser knows, for the picker's suggestions.
 *
 * @returns The zone names, or none when the browser cannot list them.
 */
const knownZones = (): string[] => {
  try {
    return Intl.supportedValuesOf('timeZone');
  } catch {
    return [];
  }
};

/**
 * The viewer's own timezone, which a new schedule starts in.
 *
 * @returns The IANA zone name.
 */
const viewerZone = (): string =>
  Intl.DateTimeFormat().resolvedOptions().timeZone;

/**
 * The name a team member reads as.
 *
 * @param member - The member.
 * @returns Their written name, display name or email.
 */
const memberLabel = (member: TeamMemberRead): string =>
  member.full_name !== undefined && member.full_name !== ''
    ? member.full_name
    : (member.display_name ?? member.email);

/**
 * A new layer's draft: a weekly rotation handing off at 09:00 from today.
 *
 * @returns The draft.
 */
const newLayer = (): LayerDraft => ({
  key: nextDraftKey(),
  layerId: null,
  name: '',
  participants: [],
  rotationDays: 7,
  handoffTime: '09:00',
  startsOn: toLocalDay(new Date()),
  restricted: false,
  weekdays: [0, 1, 2, 3, 4],
  restrictionStart: '09:00',
  restrictionEnd: '17:00',
});

/**
 * The draft a saved layer opens into.
 *
 * @param layer - The stored layer.
 * @returns The draft.
 */
const layerDraftOf = (layer: OncallLayerRead): LayerDraft => ({
  key: layer.layer_id,
  layerId: layer.layer_id,
  name: layer.name,
  participants: layer.participants.map((participant) => participant.id),
  rotationDays: layer.rotation_days,
  handoffTime: layer.handoff_time,
  startsOn: layer.starts_on,
  restricted: layer.restriction !== undefined && layer.restriction !== null,
  weekdays: layer.restriction?.weekdays ?? [0, 1, 2, 3, 4],
  restrictionStart: layer.restriction?.start ?? '09:00',
  restrictionEnd: layer.restriction?.end ?? '17:00',
});

/**
 * The draft a saved schedule opens into.
 *
 * @param row - The stored schedule.
 * @returns The draft.
 */
const scheduleDraftOf = (row: OncallScheduleRead): ScheduleDraft => ({
  name: row.name,
  description: row.description,
  timezone: row.timezone,
  layers: row.layers.map(layerDraftOf),
});

/**
 * The body a layer draft sends.
 *
 * @param draft - The layer draft.
 * @returns The layer as the API takes it.
 */
const layerBodyOf = (draft: LayerDraft): OncallLayerBody => ({
  ...(draft.layerId === null ? {} : { layer_id: draft.layerId }),
  name: draft.name.trim(),
  participants: draft.participants.map((id) => ({ kind: 'user', id })),
  rotation_days: draft.rotationDays,
  handoff_time: draft.handoffTime,
  starts_on: draft.startsOn,
  restriction: draft.restricted
    ? {
        weekdays: draft.weekdays,
        start: draft.restrictionStart,
        end: draft.restrictionEnd,
      }
    : null,
});

/**
 * The body a schedule draft sends; its layers replace the stored ones whole.
 *
 * @param draft - The schedule draft.
 * @returns The schedule as the API takes it.
 */
const scheduleBodyOf = (
  draft: ScheduleDraft
): Required<OncallScheduleUpdate> => ({
  name: draft.name.trim(),
  description: draft.description,
  timezone: draft.timezone.trim(),
  layers: draft.layers.map(layerBodyOf),
});

/**
 * Whether a layer draft can be saved.
 *
 * @param layer - The layer draft.
 * @returns True when it has people, a rotation, a start day and its window.
 */
const layerValid = (layer: LayerDraft): boolean =>
  layer.participants.length > 0 &&
  layer.rotationDays >= 1 &&
  layer.rotationDays <= 365 &&
  layer.handoffTime !== '' &&
  layer.startsOn !== '' &&
  (!layer.restricted ||
    (layer.weekdays.length > 0 &&
      layer.restrictionStart !== '' &&
      layer.restrictionEnd !== ''));

/** Props for LayerFields. */
interface LayerFieldsProps {
  index: number;
  layer: LayerDraft;
  members: TeamMemberRead[];
  nameOf: (userId: string) => string;
  onChange: (change: Partial<LayerDraft>) => void;
  onRemove: () => void;
}

/**
 * One layer's rotation: its people in turn order, how long each holds it,
 * when it hands off, from which day, and an optional weekly window.
 *
 * @param props - The layer draft and its change handlers.
 * @returns The layer's fields.
 */
const LayerFields: React.FC<LayerFieldsProps> = ({
  index,
  layer,
  members,
  nameOf,
  onChange,
  onRemove,
}) => {
  const baseId = useId();
  const title = `Layer ${String(index + 1)}`;
  const addable = members.filter(
    (member) => !layer.participants.includes(member.user_id)
  );
  const toggleDay = (day: number): void => {
    onChange({
      weekdays: layer.weekdays.includes(day)
        ? layer.weekdays.filter((held) => held !== day)
        : [...layer.weekdays, day].sort((a, b) => a - b),
    });
  };
  const fieldClass = 'flex flex-col gap-1 text-xs text-text-muted';
  return (
    <fieldset
      aria-label={title}
      className="space-y-2 rounded-md border border-line p-3"
    >
      <div className="flex items-center justify-between gap-2">
        <legend className="text-sm font-medium text-text">{title}</legend>
        <IconButton size="sm" label={`Remove ${title}`} onClick={onRemove}>
          <LuTrash2 className="h-3.5 w-3.5" />
        </IconButton>
      </div>
      <div className="flex flex-wrap gap-3">
        <label className={fieldClass}>
          Layer name
          <Input
            className="w-40"
            value={layer.name}
            maxLength={120}
            onChange={(event) => {
              onChange({ name: event.target.value });
            }}
          />
        </label>
        <label className={fieldClass}>
          Days per shift
          <Input
            type="number"
            min={1}
            max={365}
            className="w-20"
            value={String(layer.rotationDays)}
            onChange={(event) => {
              const value = Math.trunc(Number(event.target.value));
              onChange({ rotationDays: Number.isFinite(value) ? value : 1 });
            }}
          />
        </label>
        <label className={fieldClass}>
          Handoff time
          <Input
            type="time"
            className="w-28"
            value={layer.handoffTime}
            onChange={(event) => {
              onChange({ handoffTime: event.target.value });
            }}
          />
        </label>
        <label className={fieldClass}>
          Starts on
          <Input
            type="date"
            className="w-40"
            value={layer.startsOn}
            onChange={(event) => {
              onChange({ startsOn: event.target.value });
            }}
          />
        </label>
      </div>
      <div className="space-y-1">
        <p className="text-xs text-text-muted">People, in turn order</p>
        {layer.participants.length === 0 ? (
          <p className="text-xs text-text-faint">Nobody yet.</p>
        ) : (
          <ol aria-label={`${title} people`} className="flex flex-wrap gap-1">
            {layer.participants.map((userId, position) => (
              <li
                key={userId}
                className="flex items-center gap-1 rounded-sm bg-raised px-1.5 py-0.5 text-xs text-text"
              >
                <span>
                  {String(position + 1)}. {nameOf(userId)}
                </span>
                <IconButton
                  size="sm"
                  label={`Remove ${nameOf(userId)} from ${title}`}
                  onClick={() => {
                    onChange({
                      participants: layer.participants.filter(
                        (held) => held !== userId
                      ),
                    });
                  }}
                >
                  <LuX className="h-3 w-3" />
                </IconButton>
              </li>
            ))}
          </ol>
        )}
        <Select
          id={`${baseId}-add`}
          aria-label={`Add a person to ${title}`}
          className="w-56"
          value=""
          disabled={addable.length === 0}
          onChange={(event) => {
            if (event.target.value === '') return;
            onChange({
              participants: [...layer.participants, event.target.value],
            });
          }}
        >
          <option value="">Add a person</option>
          {addable.map((member) => (
            <option key={member.user_id} value={member.user_id}>
              {memberLabel(member)}
            </option>
          ))}
        </Select>
      </div>
      <div className="space-y-1">
        <label className="flex items-center gap-2 text-xs text-text-muted">
          <input
            type="checkbox"
            checked={layer.restricted}
            onChange={(event) => {
              onChange({ restricted: event.target.checked });
            }}
          />
          Only on chosen days and hours
        </label>
        {layer.restricted && (
          <div className="flex flex-wrap items-center gap-2">
            <div
              role="group"
              aria-label={`${title} days`}
              className="flex gap-1"
            >
              {WEEKDAY_SHORT.map((day, dayIndex) => (
                <Button
                  key={day}
                  size="sm"
                  variant={
                    layer.weekdays.includes(dayIndex) ? 'primary' : 'ghost'
                  }
                  aria-pressed={layer.weekdays.includes(dayIndex)}
                  onClick={() => {
                    toggleDay(dayIndex);
                  }}
                >
                  {day}
                </Button>
              ))}
            </div>
            <Input
              type="time"
              aria-label={`${title} window start`}
              className="w-28"
              value={layer.restrictionStart}
              onChange={(event) => {
                onChange({ restrictionStart: event.target.value });
              }}
            />
            <span className="text-xs text-text-muted">to</span>
            <Input
              type="time"
              aria-label={`${title} window end`}
              className="w-28"
              value={layer.restrictionEnd}
              onChange={(event) => {
                onChange({ restrictionEnd: event.target.value });
              }}
            />
          </div>
        )}
      </div>
    </fieldset>
  );
};

/** Props for ScheduleForm. */
interface ScheduleFormProps {
  initial: ScheduleDraft;
  members: TeamMemberRead[];
  nameOf: (userId: string) => string;
  zones: string[];
  submitLabel: string;
  onSubmit: (draft: ScheduleDraft) => Promise<unknown>;
  onCancel: () => void;
}

/**
 * A schedule's name, timezone and layers; Escape cancels.
 *
 * @param props - The starting draft, the people to choose from and the handlers.
 * @returns The form.
 */
const ScheduleForm: React.FC<ScheduleFormProps> = ({
  initial,
  members,
  nameOf,
  zones,
  submitLabel,
  onSubmit,
  onCancel,
}) => {
  const baseId = useId();
  const [draft, setDraft] = useState<ScheduleDraft>(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const setLayer = (key: string, change: Partial<LayerDraft>): void => {
    setDraft((held) => ({
      ...held,
      layers: held.layers.map((layer) =>
        layer.key === key ? { ...layer, ...change } : layer
      ),
    }));
  };

  const valid =
    draft.name.trim() !== '' &&
    draft.timezone.trim() !== '' &&
    draft.layers.every(layerValid);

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
        onSubmit(draft)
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
          message={errorMessage(error, 'Could not save that schedule.')}
        />
      )}
      <div className="flex flex-wrap gap-3">
        <label className="flex flex-col gap-1 text-xs text-text-muted">
          Schedule name
          <Input
            className="w-56"
            value={draft.name}
            maxLength={120}
            autoFocus
            onChange={(event) => {
              setDraft((held) => ({ ...held, name: event.target.value }));
            }}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-text-muted">
          Timezone
          <Input
            className="w-56"
            list={`${baseId}-zones`}
            value={draft.timezone}
            onChange={(event) => {
              setDraft((held) => ({ ...held, timezone: event.target.value }));
            }}
          />
        </label>
        <datalist id={`${baseId}-zones`}>
          {zones.map((zone) => (
            <option key={zone} value={zone} />
          ))}
        </datalist>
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
      <p className="text-xs text-text-muted">
        Later layers win over earlier ones where both cover an hour.
      </p>
      {draft.layers.map((layer, index) => (
        <LayerFields
          key={layer.key}
          index={index}
          layer={layer}
          members={members}
          nameOf={nameOf}
          onChange={(change) => {
            setLayer(layer.key, change);
          }}
          onRemove={() => {
            setDraft((held) => ({
              ...held,
              layers: held.layers.filter((row) => row.key !== layer.key),
            }));
          }}
        />
      ))}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          variant="ghost"
          disabled={draft.layers.length >= 10}
          onClick={() => {
            setDraft((held) => ({
              ...held,
              layers: [...held.layers, newLayer()],
            }));
          }}
        >
          Add layer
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

/** Props for OverrideForm. */
interface OverrideFormProps {
  initial: OverrideDraft;
  members: TeamMemberRead[];
  submitLabel: string;
  onSubmit: (body: OncallOverrideCreate) => Promise<unknown>;
  onCancel: () => void;
}

/**
 * Who covers and over which window, in the viewer's local time; Escape cancels.
 *
 * @param props - The starting draft, the people to choose from and the handlers.
 * @returns The form.
 */
const OverrideForm: React.FC<OverrideFormProps> = ({
  initial,
  members,
  submitLabel,
  onSubmit,
  onCancel,
}) => {
  const [draft, setDraft] = useState<OverrideDraft>(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const startsAt = fromLocalInput(draft.startsAt);
  const endsAt = fromLocalInput(draft.endsAt);
  const ordered =
    startsAt !== null &&
    endsAt !== null &&
    new Date(endsAt) > new Date(startsAt);
  const valid = draft.userId !== '' && ordered;

  return (
    <form
      aria-label={submitLabel}
      className="space-y-2 rounded-md border border-line p-3"
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault();
          onCancel();
        }
      }}
      onSubmit={(event) => {
        event.preventDefault();
        if (!valid || saving || startsAt === null || endsAt === null) return;
        setSaving(true);
        setError(null);
        onSubmit({
          user_id: draft.userId,
          starts_at: startsAt,
          ends_at: endsAt,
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
          message={errorMessage(error, 'Could not save that override.')}
        />
      )}
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-xs text-text-muted">
          Who covers
          <Select
            className="w-48"
            value={draft.userId}
            onChange={(event) => {
              setDraft((held) => ({ ...held, userId: event.target.value }));
            }}
          >
            <option value="" disabled>
              Choose a person
            </option>
            {members.map((member) => (
              <option key={member.user_id} value={member.user_id}>
                {memberLabel(member)}
              </option>
            ))}
          </Select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-text-muted">
          From
          <Input
            type="datetime-local"
            className="w-52"
            value={draft.startsAt}
            onChange={(event) => {
              setDraft((held) => ({ ...held, startsAt: event.target.value }));
            }}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-text-muted">
          Until
          <Input
            type="datetime-local"
            className="w-52"
            value={draft.endsAt}
            onChange={(event) => {
              setDraft((held) => ({ ...held, endsAt: event.target.value }));
            }}
          />
        </label>
        <Button size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button size="sm" type="submit" disabled={!valid || saving}>
          {submitLabel}
        </Button>
      </div>
      {!ordered && draft.startsAt !== '' && draft.endsAt !== '' && (
        <p className="text-xs text-danger">The end must be after the start.</p>
      )}
    </form>
  );
};

/** Props for ScheduleDetail. */
interface ScheduleDetailProps {
  workspaceId: string;
  teamId: string;
  schedule: OncallScheduleRead;
  members: TeamMemberRead[];
  nameOf: (userId: string) => string;
  zones: string[];
  canEdit: boolean;
}

/**
 * One schedule: its timeline, its overrides, and the controls to edit or
 * delete it and to add, change or remove an override.
 *
 * @param props - The schedule, the people to show and choose from, and whether the caller may edit.
 * @returns The schedule's panel.
 */
const ScheduleDetail: React.FC<ScheduleDetailProps> = ({
  workspaceId,
  teamId,
  schedule,
  members,
  nameOf,
  zones,
  canEdit,
}) => {
  const auth = useQueryAuth();
  const window = useMemo(() => timelineWindow(new Date()), []);
  const [editing, setEditing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [overrideEditing, setOverrideEditing] = useState<string | null>(null);
  const [actionError, setActionError] = useState<unknown>(null);

  const timelineKey = oncallTimelineKey(schedule.id);
  const overridesKey = oncallOverridesKey(schedule.id);

  const { data: timeline, error: timelineError } = usePolledQuery(
    ({ signal }) =>
      getOncallTimeline(
        workspaceId,
        teamId,
        schedule.id,
        window.from.toISOString(),
        window.to.toISOString(),
        signal
      ),
    {
      parse: TimelineReadSchema,
      intervalMs: POLL_MS,
      queryKey: timelineKey,
      auth,
    }
  );
  const { data: overrideData } = usePolledQuery(
    ({ signal }) =>
      listOncallOverrides(workspaceId, teamId, schedule.id, signal),
    {
      parse: OverrideListReadSchema,
      intervalMs: POLL_MS,
      queryKey: overridesKey,
      auth,
    }
  );

  const { mutate: update } = useMutationWithRefetch(
    (body: OncallScheduleUpdate) =>
      updateOncallSchedule(workspaceId, teamId, schedule.id, body),
    [oncallSchedulesKey(teamId), timelineKey]
  );
  const { mutate: remove } = useMutationWithRefetch(
    () => deleteOncallSchedule(workspaceId, teamId, schedule.id),
    [oncallSchedulesKey(teamId)]
  );
  const { mutate: addOverride } = useMutationWithRefetch(
    (body: OncallOverrideCreate) =>
      createOncallOverride(workspaceId, teamId, schedule.id, body),
    [overridesKey, timelineKey]
  );
  const { mutate: removeOverride } = useMutationWithRefetch(
    (overrideId: string) =>
      deleteOncallOverride(workspaceId, teamId, schedule.id, overrideId),
    [overridesKey, timelineKey]
  );

  const run = (write: Promise<unknown>): void => {
    setActionError(null);
    write.catch((failure: unknown) => {
      setActionError(failure);
    });
  };

  const overrides = (overrideData?.overrides ?? []).filter(
    (row) => new Date(row.ends_at) > window.from
  );

  const replaceOverride = (
    row: OncallOverrideRead,
    body: OncallOverrideCreate
  ): Promise<void> => addOverride(body).then(() => removeOverride(row.id));

  const newOverride = (): OverrideDraft => {
    const start = new Date();
    start.setMinutes(0, 0, 0);
    start.setHours(start.getHours() + 1);
    const end = new Date(start.getTime() + 24 * 60 * 60 * 1000);
    return {
      userId: '',
      startsAt: toLocalInput(start.toISOString()),
      endsAt: toLocalInput(end.toISOString()),
    };
  };

  return (
    <div className="space-y-4">
      {actionError !== null && (
        <ErrorAlert
          message={errorMessage(actionError, 'Could not change that schedule.')}
        />
      )}
      {editing ? (
        <ScheduleForm
          initial={scheduleDraftOf(schedule)}
          members={members}
          nameOf={nameOf}
          zones={zones}
          submitLabel="Save schedule"
          onCancel={() => {
            setEditing(false);
          }}
          onSubmit={(draft) =>
            update(scheduleBodyOf(draft)).then(() => {
              setEditing(false);
            })
          }
        />
      ) : (
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1">
            <p className="text-sm font-medium text-text">{schedule.name}</p>
            {schedule.description !== '' && (
              <p className="text-xs text-text-muted">{schedule.description}</p>
            )}
            <p className="text-xs text-text-faint">
              {schedule.layers.length === 1
                ? '1 layer'
                : `${String(schedule.layers.length)} layers`}{' '}
              in {schedule.timezone}
            </p>
          </div>
          {canEdit &&
            (confirming ? (
              <div
                role="alertdialog"
                aria-label={`Delete the ${schedule.name} schedule?`}
                className="flex items-center gap-2"
              >
                <span className="text-xs text-text-muted">
                  Delete it and its overrides?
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
                    run(remove());
                  }}
                >
                  Delete
                </Button>
              </div>
            ) : (
              <div className="flex items-center gap-0.5">
                <IconButton
                  size="sm"
                  label={`Edit ${schedule.name} schedule`}
                  onClick={() => {
                    setEditing(true);
                  }}
                >
                  <LuPencil className="h-3.5 w-3.5" />
                </IconButton>
                <IconButton
                  size="sm"
                  label={`Delete ${schedule.name} schedule`}
                  onClick={() => {
                    setConfirming(true);
                  }}
                >
                  <LuTrash2 className="h-3.5 w-3.5" />
                </IconButton>
              </div>
            ))}
        </div>
      )}

      {timelineError !== null && (
        <ErrorAlert
          message={errorMessage(timelineError, 'Could not load the timeline.')}
        />
      )}
      {timeline === null ? (
        timelineError === null ? (
          <Spinner label="Loading the timeline" />
        ) : null
      ) : (
        <OncallTimeline timeline={timeline} window={window} nameOf={nameOf} />
      )}

      <div className="space-y-2">
        <h4 className="text-sm font-medium text-text">Overrides</h4>
        {overrides.length === 0 && overrideEditing !== 'new' && (
          <p className="text-xs text-text-muted">
            No current or upcoming overrides.
          </p>
        )}
        {overrides.length > 0 && (
          <ul
            aria-label="Overrides"
            className="divide-y divide-line rounded-md border border-line"
          >
            {overrides.map((row) =>
              overrideEditing === row.id ? (
                <li key={row.id} className="p-2">
                  <OverrideForm
                    initial={{
                      userId: row.user_id,
                      startsAt: toLocalInput(row.starts_at),
                      endsAt: toLocalInput(row.ends_at),
                    }}
                    members={members}
                    submitLabel="Save override"
                    onCancel={() => {
                      setOverrideEditing(null);
                    }}
                    onSubmit={(body) =>
                      replaceOverride(row, body).then(() => {
                        setOverrideEditing(null);
                      })
                    }
                  />
                </li>
              ) : (
                <li
                  key={row.id}
                  className="flex min-h-row items-center gap-3 px-3 py-2"
                >
                  <span className="min-w-0 flex-1 truncate text-sm text-text">
                    {nameOf(row.user_id)}{' '}
                    <span className="text-xs text-text-muted">
                      {new Date(row.starts_at).toLocaleString()} to{' '}
                      {new Date(row.ends_at).toLocaleString()}
                    </span>
                  </span>
                  {canEdit && (
                    <div className="flex items-center gap-0.5">
                      <IconButton
                        size="sm"
                        label={`Edit override for ${nameOf(row.user_id)}`}
                        onClick={() => {
                          setOverrideEditing(row.id);
                        }}
                      >
                        <LuPencil className="h-3.5 w-3.5" />
                      </IconButton>
                      <IconButton
                        size="sm"
                        label={`Remove override for ${nameOf(row.user_id)}`}
                        onClick={() => {
                          run(removeOverride(row.id));
                        }}
                      >
                        <LuTrash2 className="h-3.5 w-3.5" />
                      </IconButton>
                    </div>
                  )}
                </li>
              )
            )}
          </ul>
        )}
        {canEdit &&
          (overrideEditing === 'new' ? (
            <OverrideForm
              initial={newOverride()}
              members={members}
              submitLabel="Add override"
              onCancel={() => {
                setOverrideEditing(null);
              }}
              onSubmit={(body) =>
                addOverride(body).then(() => {
                  setOverrideEditing(null);
                })
              }
            />
          ) : (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setOverrideEditing('new');
              }}
            >
              New override
            </Button>
          ))}
      </div>
    </div>
  );
};

/**
 * Lists a team's on-call schedules and shows the chosen one's timeline.
 *
 * @param props - The team and whether the caller may edit.
 * @returns The section.
 */
export const OncallSection: React.FC<OncallSectionProps> = ({
  workspaceId,
  teamId,
  canEdit,
}) => {
  const auth = useQueryAuth();
  const zones = useMemo(knownZones, []);
  const [chosen, setChosen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const { data, error, isLoading } = usePolledQuery(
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
    (draft: ScheduleDraft) =>
      createOncallSchedule(workspaceId, teamId, scheduleBodyOf(draft)),
    [oncallSchedulesKey(teamId)]
  );

  const schedules = data?.schedules ?? [];
  const members = useMemo(() => memberData ?? [], [memberData]);
  const names = useMemo(
    () =>
      new Map(members.map((member) => [member.user_id, memberLabel(member)])),
    [members]
  );
  const nameOf = (userId: string): string =>
    names.get(userId) ?? 'Former member';
  const selected =
    schedules.find((row) => row.id === chosen) ?? schedules[0] ?? null;

  return (
    <section className="space-y-4">
      <div className="space-y-1">
        <h3 className="text-base font-semibold">On-call</h3>
        <p className="text-sm text-text-muted">
          Who is on call over the next 14 days. Each layer rotates through its
          people, later layers win over earlier ones, and an override wins over
          every layer.
        </p>
      </div>

      {error !== null && (
        <ErrorAlert
          message={errorMessage(error, 'Could not load the on-call schedules.')}
        />
      )}

      {isLoading || data === null ? (
        error === null ? (
          <Spinner label="Loading on-call schedules" />
        ) : null
      ) : (
        <div className="space-y-4">
          {schedules.length === 0 && !creating && (
            <p className="text-sm text-text-muted">No on-call schedules yet.</p>
          )}
          {schedules.length > 1 && (
            <label className="flex items-center gap-2 text-sm text-text-muted">
              Schedule
              <Select
                className="w-56"
                value={selected?.id ?? ''}
                onChange={(event) => {
                  setChosen(event.target.value);
                }}
              >
                {schedules.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.name}
                  </option>
                ))}
              </Select>
            </label>
          )}
          {selected !== null && !creating && (
            <ScheduleDetail
              key={selected.id}
              workspaceId={workspaceId}
              teamId={teamId}
              schedule={selected}
              members={members}
              nameOf={nameOf}
              zones={zones}
              canEdit={canEdit}
            />
          )}
          {canEdit &&
            (creating ? (
              <ScheduleForm
                initial={{
                  name: '',
                  description: '',
                  timezone: viewerZone(),
                  layers: [newLayer()],
                }}
                members={members}
                nameOf={nameOf}
                zones={zones}
                submitLabel="Create schedule"
                onCancel={() => {
                  setCreating(false);
                }}
                onSubmit={(draft) =>
                  create(draft).then((row) => {
                    setChosen(row.id);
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
                New schedule
              </Button>
            ))}
        </div>
      )}
    </section>
  );
};

export default OncallSection;
