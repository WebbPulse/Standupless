/**
 * Every project in the workspace, laid out as a dense list, a board or a
 * timeline. The list shows icon and name, then the properties the Display
 * menu keeps on: the summary, next milestone and dependency flags beside the
 * name, and columns for health, priority, status, lead, members, start and
 * target dates, teams, initiatives, issues, created, updated and completed dates, and
 * progress. Hidden columns leave the grid, and health, priority, status, lead
 * and both dates edit from the row without opening it. The board puts
 * projects in columns by the grouping and moves them between columns by
 * dragging, and can drop columns that hold nothing; the timeline draws them
 * as bars from start to target date with the chosen properties beside each
 * name, stepping earlier or later a screen at a time. Rows group by status, health, priority,
 * initiative, lead, member, team, start date or target date in either
 * direction, the list can group again
 * inside each group, rows order by date, name, priority or progress, and
 * closed projects show for all time, a recent window or not at all. Filters
 * narrow by status, lead, label, customer, team, and whether an open blocker
 * holds a project up or it holds another up, and the Filter menu adds health,
 * priority, members, start and target date bounds and last update age as
 * chips removed one at a time; on a team the page can keep only the
 * projects that team leads. Ctrl or Cmd and B flips between list and board.
 * The arrangement is saved to the account and carried in the URL so an
 * arranged page can be shared. Filtered to a parent team, the page
 * includes the projects of its visible sub-teams, with the issue list's
 * toggle to show the team alone. The arrangement and filters save as a view
 * of projects, and opened as that view the page starts from what it stores,
 * keeps changes in the URL until they are saved over it or as a new view,
 * and leaves the account's own arrangement alone. Projects on the list and
 * the board select the way issues do, with x, Shift and an arrow, a Shift
 * click or Cmd and A, and the bar that rises sets status, lead, priority,
 * target date, labels or initiative on all of them, or deletes them. Handed
 * a scope, such as an initiative's projects, the page renders as a tab
 * inside another page: it keeps only the scope's projects, files new ones
 * into it, keeps its arrangement in the URL alone, and offers no saved view.
 * While pages of projects are still to come, the list and the timeline draw
 * only the rows whose place is final, with placeholders in the list below
 * them, so no section moves once it is on screen.
 * An empty list or timeline offers Clear filters when filters hide every
 * project, and New project with its shortcut when there is none yet and the
 * viewer may create one.
 */

import React, { useCallback, useMemo, useRef, useState } from 'react';
import { invalidateQueries } from '@webbpulse/api-client/react';
import {
  LuBookmarkPlus,
  LuBuilding2,
  LuCalendar,
  LuChevronRight,
  LuCircleAlert,
  LuCircleDashed,
  LuDiamond,
  LuGoal,
  LuListFilter,
  LuPencil,
  LuPlus,
  LuSignal,
  LuTag,
  LuTarget,
  LuUserRound,
  LuX,
} from 'react-icons/lu';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import {
  archiveProject,
  deleteProject,
  unarchiveProject,
  updateProject,
} from '../../api/planning';
import { IMPORTANT_CUSTOMER } from '../../api/issues';
import { ARCHIVE_ISSUE_KEYS } from '../../components/issues/view/propertyKeys';
import {
  createView,
  updateView,
  type SavedViewDisplayRead,
  type SavedViewFilter,
} from '../../api/views';
import {
  SAVE_VIEW_KEYS,
  SaveViewDialog,
  refreshViewLists,
  saveViewTitle,
  type ViewDetails,
} from '../../components/issues/view/IssueViewPage';
import BulkBar, {
  type BulkBarMenuItem,
} from '../../components/issues/view/BulkBar';
import CreateProjectDialog from '../../components/planning/CreateProjectDialog';
import {
  ConfirmDeleteProjectsDialog,
  ProjectBulkCommand,
  type ProjectBulkProperty,
  type ProjectBulkWrite,
} from '../../components/planning/ProjectBulkCommand';
import ProgressRing from '../../components/planning/ProgressRing';
import { PriorityPicker } from '../../components/issues/PropertyPickers';
import ViewSubscribeButton from '../../components/issues/view/ViewSubscribeButton';
import PlanningDatePicker from '../../components/planning/PlanningDatePicker';
import { isCoarse } from '../../lib/dateResolution';
import {
  HealthPicker,
  LeadPicker,
  ProjectLabelsPicker,
  ProjectStatusPicker,
  TeamKey,
} from '../../components/planning/ProjectPickers';
import ProjectDependencyMarkers, {
  heldProjects,
  openBlockers,
} from '../../components/planning/ProjectDependencyMarkers';
import ProjectGroupGlyph from '../../components/planning/ProjectGroupGlyph';
import UpdateDueBadge from '../../components/planning/UpdateDueBadge';
import ProjectIcon from '../../components/planning/ProjectIcon';
import ProjectStatusGlyph from '../../components/planning/ProjectStatusGlyph';
import ProjectInitiativeChips from '../../components/planning/ProjectInitiativeChips';
import ProjectsBoard from '../../components/planning/ProjectsBoard';
import ProjectsDisplayMenu from '../../components/planning/ProjectsDisplayMenu';
import ProjectTimeline, {
  TimelineControls,
  type ProjectTimelineHandle,
} from '../../components/planning/ProjectTimeline';
import { ErrorAlert } from '../../components/ui/alert';
import LoadError from '../../components/ui/load-error';
import Avatar from '../../components/ui/avatar';
import Button, { IconButton } from '../../components/ui/button';
import ListEndFoot from '../../components/ui/list-end-foot';
import type { ComboboxOption } from '../../components/ui/combobox';
import EmptyState, { EmptyStateButton } from '../../components/ui/empty-state';
import FavoriteButton from '../../components/ui/FavoriteButton';
import FilterButton from '../../components/ui/filter-button';
import { FilterRow } from '../../components/ui/page-header';
import { SkeletonRows } from '../../components/ui/skeleton';
import { useTruncationTooltip } from '../../components/ui/truncated-text';
import SubTeamToggle from '../../components/workspace/SubTeamToggle';
import TeamTabs from '../../components/workspace/TeamTabs';
import WorkspaceShell, {
  type WorkspaceShellProps,
} from '../../components/workspace/WorkspaceShell';
import { useAuth } from '../../hooks/useAuth';
import { useCustomers } from '../../hooks/useCustomers';
import { useProjectLabels } from '../../hooks/useProjectLabels';
import useCloseProjectPrompt from '../../hooks/useCloseProjectPrompt';
import { useInitiatives } from '../../hooks/useInitiatives';
import { useListKeyboardNav } from '../../hooks/useListKeyboardNav';
import { usePlanningTeamLists } from '../../hooks/usePlanningTeamLists';
import { useShortcut } from '../../hooks/useShortcuts';
import { useProjectMoves } from '../../hooks/useProjectMoves';
import { useProjectSelection } from '../../hooks/useProjectSelection';
import { useProjectsDisplay } from '../../hooks/useProjectsDisplay';
import { useProjectsDisplayDefault } from '../../hooks/useProjectsDisplayDefault';
import { useTeam } from '../../hooks/useTeam';
import { useTimelineShortcuts } from '../../hooks/useTimelineShortcuts';
import { useWorkspace } from '../../hooks/useWorkspace';
import { useProjectStatuses } from '../../hooks/useProjectStatuses';
import { useSteadyProjects } from '../../hooks/useSteadyProjects';
import {
  usePagedWorkspaceProjects,
  type useWorkspaceProjects,
} from '../../hooks/useWorkspaceProjects';
import { ROLL_UP_PARAM, useSubTeamRollUp } from '../../hooks/useSubTeamRollUp';
import ProjectPropertyFilterBar from '../../components/planning/ProjectPropertyFilterBar';
import {
  EMPTY_PROPERTY_FILTERS,
  PROPERTY_FILTER_KEYS,
  PROPERTY_PARAMS,
  hasPropertyFilters,
  matchesPropertyFilters,
  propertyParamText,
  readPropertyFilters,
  type ProjectPropertyFilters,
} from '../../lib/projectPropertyFilters';
import { isFeatureOn } from '../../lib/features';
import { canWriteIssues, isTeamAdmin } from '../../lib/capabilities';
import { cn } from '@webbpulse/ui';
import { slotIndex } from '../../lib/dropSlot';
import { errorMessage } from '../../lib/errors';
import { sharedChange, viewVisibility } from '../../lib/issueView';
import {
  personAvatar,
  personLabel,
  type Assignable,
} from '../../lib/issuePeople';
import { useOptimisticRecord } from '../../lib/optimistic';
import { projectPath, viewPath } from '../../lib/paths';
import { progressPercent } from '../../lib/planningDisplay';
import { canEditProject } from '../../lib/planningModel';
import {
  listOrderedProjectStatuses,
  matchesStatusFilter,
} from '../../lib/projectStatuses';
import {
  CUSTOMER_PROJECT_ORDERINGS,
  DEFAULT_PROJECTS_DISPLAY,
  PROJECTS_DISPLAY_FIELDS,
  PROJECT_COLUMN_LABELS,
  TIMELINE_PROJECT_COLUMNS,
  columnList,
  columnValue,
  directedGroups,
  effectiveRows,
  groupPatch,
  groupProjects,
  groupValue,
  manualPlacements,
  settledGroups,
  sortProjects,
  withinClosedWindow,
  withinLeadTeams,
  type DependencyLinesChoice,
  type EmptyColumnsChoice,
  type InitiativeName,
  type LeadTeamChoice,
  type ProjectColumn,
  type ProjectGroup,
  type ProjectGrouping,
  type ProjectMove,
} from '../../lib/projectList';
import { shortDateLabel } from '../../lib/propertyOptions';
import {
  orderedStatuses,
  type FlagFilter,
  projectViewBase,
  sameProjectFilter,
  toProjectViewFilter,
} from '../../lib/projectView';
import { viewKey } from '../../lib/queryKeys';
import { showErrorToast, showToast } from '../../lib/toast';
import type {
  MemberRole,
  ProjectLabelRead,
  ProjectMilestoneMarkerRead,
  ProjectRead,
  ProjectStatus,
  ProjectUpdate,
  TeamRead,
} from '../../types/Api';
import {
  COLUMN_TIERS,
  PROJECT_GRID,
  PROJECT_LIST_CONTAINER,
  TIER_BLOCK,
  TIER_FLEX,
  gridColumns,
  projectGridTracks,
  type GridColumn,
} from '../../lib/projectListLayout';
import { teamTree } from '../../lib/teamOrder';
import type { TimelineZoom } from '../../lib/timeline';

/** The yes and no choices of the blocked and blocking filters. */
const FLAG_OPTIONS: ComboboxOption[] = [
  { value: 'true', label: 'Yes' },
  { value: 'false', label: 'No' },
];

/** Whether a project passes a yes or no filter, every project when it is unset. */
const flagMatches = (filter: string, holds: boolean): boolean =>
  filter === '' || (filter === 'true') === holds;

/** The statuses a closed project holds, hidden as board columns with completed projects. */
const CLOSED_STATUSES: ReadonlySet<ProjectStatus> = new Set([
  'completed',
  'canceled',
]);

/** The filter value that asks for projects with no lead. */
const NO_LEAD = 'none';

/** The filter value that asks for projects with no label. */
const NO_LABEL = 'none';

/** How each column's header cell sits over its column. */
const HEADER_CLASSES: Record<GridColumn, string> = {
  health: cn(TIER_BLOCK[COLUMN_TIERS.health], 'px-2'),
  priority: cn(TIER_BLOCK[COLUMN_TIERS.priority], 'text-center'),
  status: cn(TIER_BLOCK[COLUMN_TIERS.status], 'px-2'),
  lead: cn(TIER_BLOCK[COLUMN_TIERS.lead], 'text-center'),
  members: TIER_BLOCK[COLUMN_TIERS.members],
  initiative: TIER_BLOCK[COLUMN_TIERS.initiative],
  start: cn(TIER_BLOCK[COLUMN_TIERS.start], 'px-2'),
  target: cn(TIER_BLOCK[COLUMN_TIERS.target], 'px-2'),
  teams: TIER_BLOCK[COLUMN_TIERS.teams],
  issues: cn(TIER_BLOCK[COLUMN_TIERS.issues], 'text-right'),
  important: cn(TIER_BLOCK[COLUMN_TIERS.important], 'text-right'),
  created: TIER_BLOCK[COLUMN_TIERS.created],
  updated: TIER_BLOCK[COLUMN_TIERS.updated],
  completed: TIER_BLOCK[COLUMN_TIERS.completed],
  progress: 'text-right',
  id: TIER_BLOCK[COLUMN_TIERS.id],
};

/** The short header text of each column, where the header names it. */
const HEADER_LABELS: Record<GridColumn, string> = {
  ...PROJECT_COLUMN_LABELS,
  start: 'Start',
  target: 'Target',
  important: 'Important',
};

/** How a stored timestamp reads in a date column, or a dash when there is none. */
const timestampLabel = (value: string | null | undefined): string =>
  value === null || value === undefined || value === ''
    ? '-'
    : shortDateLabel(value.slice(0, 10));

/** The project's next open milestone beside its name, or how many are done when all are. */
const NextMilestone: React.FC<{
  markers: ProjectMilestoneMarkerRead[] | undefined;
}> = ({ markers }) => {
  if (markers === undefined || markers.length === 0) return null;
  const next = markers.find((marker) => !marker.completed);
  const done = markers.filter((marker) => marker.completed).length;
  return (
    <span
      title={`${String(done)} of ${String(markers.length)} milestones done`}
      className="hidden max-w-40 min-w-0 shrink-[100] items-center gap-1 text-xs text-text-muted @min-[60rem]:flex"
    >
      <LuDiamond aria-hidden="true" className="h-3 w-3 shrink-0" />
      <span className="truncate">
        {next === undefined
          ? `${String(done)}/${String(markers.length)}`
          : next.name}
      </span>
    </span>
  );
};

/** Up to three member avatars, with a count of the rest. */
const MemberAvatars: React.FC<{
  memberIds: string[];
  people: Assignable[];
}> = ({ memberIds, people }) => {
  const members = memberIds
    .map((id) => people.find((person) => person.user_id === id))
    .filter((person): person is Assignable => person !== undefined);
  return (
    <span
      className={cn(
        'pointer-events-none min-w-0 items-center',
        TIER_FLEX[COLUMN_TIERS.members]
      )}
    >
      {members.slice(0, 3).map((person) => (
        <span key={person.user_id} className="-ml-1 first:ml-0">
          <Avatar
            name={personLabel(person)}
            src={personAvatar(person)}
            size="xs"
          />
        </span>
      ))}
      {members.length > 3 && (
        <span className="ml-1 text-2xs text-text-faint">
          +{String(members.length - 3)}
        </span>
      )}
      <span className="sr-only">
        {members.length === 0
          ? 'No members'
          : `Members ${members.map(personLabel).join(', ')}`}
      </span>
    </span>
  );
};

/** A blocked or blocking filter value, `true`, `false`, or empty when unset. */
const flagParam = (value: string): FlagFilter =>
  value === 'true' || value === 'false' ? value : '';
/** The customer filter value for projects no customer asked for. */
const NO_CUSTOMER = 'none';
/** The URL parameter that lists archived projects too. */
const ARCHIVED_PARAM = 'archived';

/** Props for ProjectRow: one project and what the row needs to edit it. */
interface ProjectRowProps {
  project: ProjectRead;
  slug: string;
  workspaceId: string;
  teams: TeamRead[];
  people: Assignable[];
  /** The workspace's project labels, for the label chips and picker. */
  projectLabels: ProjectLabelRead[];
  /** The workspace's initiatives by id, for the initiative chips. */
  initiatives: ReadonlyMap<string, InitiativeName>;
  /** Every loaded project by id, so the dependency flags can name their projects. */
  byId: ReadonlyMap<string, ProjectRead>;
  /** The columns shown beside the name, in drawing order. */
  shown: readonly ProjectColumn[];
  workspaceRole: MemberRole | null | undefined;
  isActive: boolean;
  rowRef: (node: HTMLElement | null) => void;
  onPointerEnter: () => void;
  refreshKey: ReturnType<typeof useWorkspaceProjects>['queryKey'];
  /** Whether the row is the one being dragged, drawn faded. */
  dragging?: boolean;
  /** Starts dragging the row to reorder it, or undefined where it cannot move. */
  onDragStart?: ((event: React.DragEvent) => void) | undefined;
  onDragEnd?: (() => void) | undefined;
  /** Whether the row is selected. */
  selected?: boolean;
  /** Whether anything is selected, which keeps every checkbox showing. */
  selecting?: boolean;
  /** Picks or drops the row, or the run from the last pick with `range`. */
  onSelect?: ((range: boolean) => void) | undefined;
}

/**
 * One project as a table row. The whole row opens the project; the health,
 * priority, status, lead and date cells sit above that link and edit in
 * place, optimistically. An editable row drags to reorder within its group.
 */
const ProjectRow: React.FC<ProjectRowProps> = ({
  project: server,
  slug,
  workspaceId,
  teams,
  people,
  projectLabels,
  initiatives,
  byId,
  shown,
  workspaceRole,
  isActive,
  rowRef,
  onPointerEnter,
  refreshKey,
  dragging = false,
  onDragStart,
  onDragEnd,
  selected = false,
  selecting = false,
  onSelect,
}) => {
  const { value, update } = useOptimisticRecord<ProjectRead, ProjectUpdate>(
    server,
    {
      write: (patch) => updateProject(workspaceId, server.project_id, patch),
      isSame: (left, right) => left.project_id === right.project_id,
      invalidate: refreshKey,
      failureMessage: (error) =>
        errorMessage(
          error,
          'Could not update that project. It has been undone.'
        ),
    }
  );
  const project = value ?? server;
  const closePrompt = useCloseProjectPrompt({ workspaceId, project, update });
  const percent = progressPercent(project);
  const editable = canEditProject(workspaceRole, project, teams);
  const projectTeams = teams.filter((team) =>
    project.team_ids.includes(team.id)
  );
  const lead = people.find((person) => person.user_id === project.lead_id);
  const href = projectPath(slug, project);
  const has = (column: ProjectColumn): boolean => shown.includes(column);
  const nameTip = useTruncationTooltip<HTMLSpanElement>();

  return (
    <li
      ref={rowRef}
      data-project-id={project.project_id}
      aria-selected={selected}
      draggable={editable && onDragStart !== undefined}
      onDragStart={onDragStart}
      onDragEnd={onDragEnd}
      onPointerEnter={onPointerEnter}
      style={projectGridTracks(shown)}
      className={cn(
        PROJECT_GRID,
        'group/row relative h-11 border-b border-line px-4 text-sm transition-colors duration-100 hover:bg-surface has-[a:active]:bg-raised lg:px-6',
        isActive && 'bg-surface',
        selected && 'bg-accent-soft hover:bg-accent-soft',
        dragging && 'opacity-40'
      )}
    >
      <Link
        to={href}
        draggable={false}
        aria-label={project.name}
        data-hover="parent"
        {...nameTip.handlers}
        onClick={(event) => {
          if (event.shiftKey && onSelect !== undefined) {
            event.preventDefault();
            onSelect(true);
          }
        }}
        className="absolute inset-0 focus-visible:ring-1 focus-visible:ring-accent focus-visible:outline-none focus-visible:ring-inset"
      />
      <div className="pointer-events-none flex min-w-0 items-center gap-2.5">
        {onSelect === undefined ? (
          <ProjectIcon icon={project.icon} color={project.color} />
        ) : (
          <span className="relative flex shrink-0 items-center justify-center">
            <ProjectIcon
              icon={project.icon}
              color={project.color}
              className={cn(
                selecting || selected
                  ? 'invisible'
                  : 'group-hover/row:invisible pointer-coarse:visible!'
              )}
            />
            <input
              type="checkbox"
              aria-label={`Select ${project.name}`}
              checked={selected}
              onChange={(event) => {
                onSelect((event.nativeEvent as MouseEvent).shiftKey);
              }}
              onKeyDown={(event) => {
                if (event.key === ' ') event.stopPropagation();
              }}
              className={cn(
                'pointer-events-auto absolute inset-0 z-10 m-auto h-3.5 w-3.5 cursor-pointer accent-accent',
                !selecting &&
                  !selected &&
                  'opacity-0 group-hover/row:opacity-100 focus-visible:opacity-100 pointer-coarse:hidden'
              )}
            />
          </span>
        )}
        <span
          ref={nameTip.ref}
          className="min-w-0 shrink truncate font-medium text-text"
        >
          {project.name}
        </span>
        {project.archived_at != null && (
          <span className="shrink-0 rounded border border-line px-1 text-[11px] text-text-muted">
            Archived
          </span>
        )}
        {has('dependencies') && (
          <ProjectDependencyMarkers project={project} byId={byId} />
        )}
        <UpdateDueBadge project={project} className="shrink-0" />
        {has('labels') && (
          <span className="pointer-events-auto relative z-10 hidden min-w-0 shrink-[100] @min-[40rem]:inline-flex">
            <ProjectLabelsPicker
              inline
              value={project.label_ids ?? []}
              labels={projectLabels}
              teamIds={project.team_ids}
              disabled={!editable}
              onChange={(labelIds) => {
                void update({ label_ids: labelIds });
              }}
            />
          </span>
        )}
        {has('milestones') && (
          <NextMilestone markers={project.milestone_markers} />
        )}
        {has('summary') &&
          project.description !== null &&
          project.description !== '' && (
            <span className="hidden min-w-0 shrink-[1000] truncate text-xs text-text-faint @min-[72rem]:block">
              {project.description.split('\n')[0]}
            </span>
          )}
      </div>
      {has('health') && (
        <div className={cn('relative z-10', TIER_BLOCK[COLUMN_TIERS.health])}>
          <HealthPicker
            variant="rail"
            value={project.health}
            disabled={!editable}
            onChange={(health) => {
              void update({ health });
            }}
          />
        </div>
      )}
      {has('priority') && (
        <div
          className={cn(
            'relative z-10 min-w-0 justify-center',
            TIER_FLEX[COLUMN_TIERS.priority]
          )}
        >
          <PriorityPicker
            variant="icon"
            value={project.priority}
            disabled={!editable}
            onChange={(priority) => {
              void update({ priority });
            }}
          />
        </div>
      )}
      {has('status') && (
        <div className={cn('relative z-10', TIER_BLOCK[COLUMN_TIERS.status])}>
          <ProjectStatusPicker
            variant="rail"
            value={project.status}
            statusId={project.status_id}
            teamIds={project.team_ids}
            percent={percent}
            disabled={!editable}
            onChange={closePrompt.changeStatus}
          />
        </div>
      )}
      {has('lead') && (
        <div
          className={cn(
            'relative z-10 min-w-0 justify-center',
            TIER_FLEX[COLUMN_TIERS.lead]
          )}
        >
          <LeadPicker
            variant="icon"
            value={project.lead_id}
            people={people}
            disabled={!editable}
            onChange={(leadId) => {
              void update({ lead_id: leadId });
            }}
          />
        </div>
      )}
      {has('members') && (
        <MemberAvatars memberIds={project.member_ids} people={people} />
      )}
      {has('start') && (
        <div
          className={cn(
            'relative z-10 min-w-0 tabular-nums',
            TIER_BLOCK[COLUMN_TIERS.start]
          )}
        >
          <PlanningDatePicker
            variant="rail"
            field="Start date"
            edge="start"
            icon={null}
            emptyLabel="No date"
            value={project.start_date}
            resolution={project.start_date_resolution}
            disabled={!editable}
            {...(project.target_date === null
              ? {}
              : { max: project.target_date })}
            onChange={(start, resolution) => {
              void update({
                start_date: start,
                ...(isCoarse(resolution)
                  ? { start_date_resolution: resolution }
                  : {}),
              });
            }}
          />
        </div>
      )}
      {has('target') && (
        <div
          className={cn(
            'relative z-10 min-w-0 tabular-nums',
            TIER_BLOCK[COLUMN_TIERS.target]
          )}
        >
          <PlanningDatePicker
            variant="rail"
            field="Target date"
            edge="end"
            icon={null}
            emptyLabel="No date"
            value={project.target_date}
            resolution={project.target_date_resolution}
            disabled={!editable}
            {...(project.start_date === null
              ? {}
              : { min: project.start_date })}
            onChange={(target, resolution) => {
              void update({
                target_date: target,
                ...(isCoarse(resolution)
                  ? { target_date_resolution: resolution }
                  : {}),
              });
            }}
          />
        </div>
      )}
      {has('teams') && (
        <span
          className={cn(
            'pointer-events-none min-w-0 items-center gap-1',
            TIER_FLEX[COLUMN_TIERS.teams]
          )}
        >
          {projectTeams.slice(0, 3).map((team) => (
            <TeamKey key={team.id} keyPrefix={team.key_prefix} />
          ))}
          {projectTeams.length > 3 && (
            <span className="text-2xs text-text-faint">
              +{String(projectTeams.length - 3)}
            </span>
          )}
          <span className="sr-only">
            {projectTeams.map((team) => team.name).join(', ')}
          </span>
        </span>
      )}
      {has('initiative') && (
        <div
          className={cn(
            'pointer-events-none relative z-10 min-w-0 items-center gap-1',
            TIER_FLEX[COLUMN_TIERS.initiative]
          )}
        >
          <ProjectInitiativeChips
            project={project}
            initiatives={initiatives}
            slug={slug}
            limit={2}
          />
        </div>
      )}
      {has('issues') && (
        <span
          className={cn(
            'pointer-events-none justify-end text-xs text-text-muted tabular-nums',
            TIER_FLEX[COLUMN_TIERS.issues]
          )}
        >
          <span aria-hidden="true">{`${String(project.counts.done)}/${String(project.counts.total)}`}</span>
          <span className="sr-only">{`${String(project.counts.done)} of ${String(project.counts.total)} issues done`}</span>
        </span>
      )}
      {has('important') && (
        <span
          className={cn(
            'pointer-events-none justify-end text-xs text-text-muted tabular-nums',
            TIER_FLEX[COLUMN_TIERS.important]
          )}
        >
          <span className="sr-only">Important customer requests </span>
          {project.customer_important_count === null ||
          project.customer_important_count === undefined
            ? '-'
            : String(project.customer_important_count)}
        </span>
      )}
      {(['created', 'updated', 'completed'] as const).map(
        (column) =>
          has(column) && (
            <span
              key={column}
              className={cn(
                'pointer-events-none truncate text-xs text-text-muted tabular-nums',
                TIER_BLOCK[COLUMN_TIERS[column]]
              )}
            >
              <span className="sr-only">{`${PROJECT_COLUMN_LABELS[column]} `}</span>
              {timestampLabel(
                column === 'created'
                  ? project.created_at
                  : column === 'updated'
                    ? project.updated_at
                    : project.completed_at
              )}
            </span>
          )
      )}
      {has('progress') && (
        <span className="pointer-events-none flex items-center justify-end gap-1.5 text-xs text-text-muted tabular-nums">
          <ProgressRing percent={percent} />
          <span>{`${String(percent)}%`}</span>
        </span>
      )}
      {has('id') && (
        <span
          className={cn(
            'pointer-events-none truncate font-mono text-xs text-text-muted',
            TIER_BLOCK[COLUMN_TIERS.id]
          )}
        >
          <span className="sr-only">ID </span>
          {project.slug_id ?? project.project_id.slice(-8).toLowerCase()}
        </span>
      )}
      {lead !== undefined && (
        <span className="sr-only">{`Lead ${personLabel(lead)}`}</span>
      )}
      {nameTip.tip}
      {closePrompt.dialog}
    </li>
  );
};

/** A list row being dragged, and the group or sub-group it reorders within. */
interface ListDrag {
  projectId: string;
  list: string;
}

/** A new project being written: the fields its column set and the teams it starts on. */
interface Creating {
  preset: ProjectMove;
  teamIds?: string[];
}

/** Which dialog is open over the page, saving a new view or editing the open one. */
type Saving = 'new' | 'details' | null;

/** The filters the page keeps in the URL. */
type FilterField =
  'team' | 'status' | 'lead' | 'blocked' | 'blocking' | 'customer' | 'label';

/** A narrower set of projects the page shows as a tab of another page. */
export interface ProjectsScope {
  /** Whether a project belongs in the scope. */
  includes: (project: ProjectRead) => boolean;
  /** The initiatives the scope covers, the only ones an initiative grouping draws. */
  initiativeIds?: ReadonlySet<string>;
  /** What a project created here starts with, such as its initiative. */
  preset: ProjectMove;
  /** Controls the scope adds beside the New project button. */
  actions?: React.ReactNode;
  /** What the page says when the scope holds no project. */
  emptyMessage: string;
  /** Called after a project is created here. */
  onCreated?: () => void;
}

/** Props for Projects. */
export interface ProjectsProps {
  /** A view of projects the page opens as, its stored filters and arrangement the base. */
  view?: SavedViewDisplayRead;
  /** What sits before the title, the way back to the views list for a view. */
  leading?: React.ReactNode;
  /** Shows only these projects, as a tab inside another page. */
  scope?: ProjectsScope;
}

/** The frame of a scoped page: its toolbar and actions in one bar above the body. */
const ScopedFrame: React.FC<WorkspaceShellProps> = ({
  toolbar,
  actions,
  children,
}) => (
  <div className="flex min-h-0 flex-1 flex-col">
    <div className="flex min-h-10 items-center gap-2 border-b border-line px-4 py-1.5 lg:px-6">
      <div className="min-w-0 flex-1">{toolbar}</div>
      {actions}
    </div>
    {children}
  </div>
);

/** A scoped page's preset under a board column's, keeping the scope's initiative. */
const scopedPreset = (
  preset: ProjectMove,
  scope: ProjectsScope | undefined
): ProjectMove =>
  scope === undefined
    ? preset
    : {
        ...scope.preset,
        ...preset,
        ...((preset.initiative_id ?? null) === null &&
        scope.preset.initiative_id !== undefined
          ? { initiative_id: scope.preset.initiative_id }
          : {}),
      };

/** The projects of the whole workspace, grouped, filtered and editable. */
export const Projects: React.FC<ProjectsProps> = ({ view, leading, scope }) => {
  const Shell = scope === undefined ? WorkspaceShell : ScopedFrame;
  const { workspace } = useWorkspace();
  const { user } = useAuth();
  const slug = workspace?.slug ?? '';
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const {
    teams,
    workspaceId,
    isLoading: isResolvingTeams,
    error: teamsError,
  } = useTeam(undefined);
  const [saving, setSaving] = useState<Saving>(null);
  const [updating, setUpdating] = useState(false);

  const base = useMemo(
    () => (view === undefined ? undefined : projectViewBase(view, teams)),
    [view, teams]
  );
  const baseOf = useCallback(
    (field: FilterField): string =>
      base === undefined
        ? ''
        : field === 'team'
          ? base.team
          : field === 'status'
            ? base.status.join(',')
            : field === 'lead'
              ? base.lead
              : base[field],
    [base]
  );
  const teamFilter = params.get('team') ?? baseOf('team');
  const statusText = params.get('status') ?? baseOf('status');
  const { statuses, isLoading: statusesLoading } = useProjectStatuses();
  const statusFilter = useMemo(
    () => orderedStatuses(statusText.split(',')),
    [statusText]
  );
  const leadFilter = params.get('lead') ?? baseOf('lead');
  const labelFilter = params.get('label') ?? baseOf('label');
  const blockedFilter = flagParam(params.get('blocked') ?? baseOf('blocked'));
  const blockingFilter = flagParam(
    params.get('blocking') ?? baseOf('blocking')
  );
  const customersShown =
    workspace !== null &&
    workspace.role !== 'guest' &&
    isFeatureOn(workspace, 'customers');
  const initiativesOn = isFeatureOn(workspace, 'initiatives');
  const customerFilter = customersShown
    ? (params.get('customer') ?? baseOf('customer'))
    : '';
  const properties = useMemo(
    () => readPropertyFilters(params, base?.properties),
    [params, base]
  );
  const filteredTeam = teams.find((team) => team.key_prefix === teamFilter);
  const teamTabsShown =
    scope === undefined &&
    view === undefined &&
    filteredTeam !== undefined &&
    params.get('team') === filteredTeam.key_prefix;
  const { fallback: displayDefault, actionsFor: defaultActionsFor } =
    useProjectsDisplayDefault({
      workspaceId,
      workspaceRole: workspace?.role,
      team: filteredTeam,
      workspacePage: teamFilter === '',
      enabled: base === undefined && scope === undefined,
    });
  const {
    display,
    change: changeDisplay,
    reset,
  } = useProjectsDisplay(
    base?.display ??
      (scope === undefined ? undefined : DEFAULT_PROJECTS_DISPLAY),
    displayDefault
  );
  const {
    layout,
    group: grouping,
    direction,
    order: ordering,
    closed,
    zoom,
  } = display;
  const subGrouping =
    layout === 'timeline' ? 'none' : effectiveRows(grouping, display.rows);
  const shownColumns = useMemo(
    () =>
      columnList(display.columns).filter(
        (column) => initiativesOn || column !== 'initiative'
      ),
    [display.columns, initiativesOn]
  );
  const baseRollUp = base?.rollUp ?? true;
  const {
    subTeams,
    rollUp,
    toggle: toggleRollUp,
  } = useSubTeamRollUp(filteredTeam, true, baseRollUp);
  const leadTeamIds = useMemo(
    () =>
      filteredTeam === undefined
        ? null
        : [filteredTeam.id, ...(rollUp ? subTeams.map((team) => team.id) : [])],
    [filteredTeam, rollUp, subTeams]
  );
  const heldRollUp = params.get(ROLL_UP_PARAM);
  const savedFilter = toProjectViewFilter({
    teamId:
      filteredTeam?.id ??
      (base !== undefined && teamFilter === base.team ? base.teamId : ''),
    status: statusFilter,
    lead: leadFilter,
    blocked: blockedFilter,
    blocking: blockingFilter,
    rollUp: heldRollUp === null ? baseRollUp : heldRollUp !== '0',
    customer: customersShown ? customerFilter : (base?.customer ?? ''),
    label: labelFilter,
    properties,
  });
  const changed =
    base !== undefined &&
    (!sameProjectFilter(savedFilter, toProjectViewFilter(base)) ||
      PROJECTS_DISPLAY_FIELDS.some(
        (field) => display[field] !== base.display[field]
      ));

  const customerOrdering =
    customersShown &&
    (CUSTOMER_PROJECT_ORDERINGS.has(ordering) ||
      shownColumns.includes('important'));
  const showArchived = params.get(ARCHIVED_PARAM) === '1';
  const narrowing = useMemo(
    () => ({
      ...(customerFilter === '' ? {} : { customer_id: [customerFilter] }),
      ...(customerOrdering
        ? {
            sort:
              ordering === 'important'
                ? ('customer_important_desc' as const)
                : ('customer_requests_desc' as const),
          }
        : {}),
      ...(showArchived ? { include_archived: true } : {}),
    }),
    [customerFilter, customerOrdering, ordering, showArchived]
  );
  const {
    projects: loaded,
    error,
    isLoading,
    queryKey,
    refetch,
    hasMore,
    isPaging,
    loadMore,
    pageError,
  } = usePagedWorkspaceProjects(
    workspaceId,
    filteredTeam?.id ?? '',
    !isResolvingTeams && (teamFilter === '' || filteredTeam !== undefined),
    rollUp,
    narrowing
  );
  const { projects, isArriving } = useSteadyProjects({
    projects: loaded,
    queryKey,
    hasMore,
    pageError,
    isPaging,
    loadMore,
  });
  const { customers } = useCustomers(workspaceId, customersShown);
  const { labels: projectLabels } = useProjectLabels(workspaceId);
  const teamIds = useMemo(() => teams.map((team) => team.id), [teams]);
  const projectsById = useMemo(
    () => new Map(projects.map((project) => [project.project_id, project])),
    [projects]
  );
  const { people } = usePlanningTeamLists(workspaceId, teamIds, {
    statuses: false,
    labels: false,
  });

  const { initiatives: allInitiatives } = useInitiatives(
    workspaceId,
    grouping === 'initiative' ||
      subGrouping === 'initiative' ||
      shownColumns.includes('initiative')
  );
  const initiativesById = useMemo(
    () =>
      new Map(
        allInitiatives.map((initiative) => [
          initiative.initiative_id,
          initiative,
        ])
      ),
    [allInitiatives]
  );
  const scopedInitiatives = scope?.initiativeIds;
  const initiatives = useMemo(
    () =>
      scopedInitiatives === undefined
        ? allInitiatives
        : allInitiatives.filter((initiative) =>
            scopedInitiatives.has(initiative.initiative_id)
          ),
    [allInitiatives, scopedInitiatives]
  );
  const scopeIncludes = scope?.includes;
  const { apply: applyMoves, move: moveProject } = useProjectMoves(
    workspaceId,
    queryKey
  );
  const [now] = useState(() => new Date());
  const timeline = useRef<ProjectTimelineHandle | null>(null);

  const [creating, setCreating] = useState<Creating | null>(null);
  const [folded, setFolded] = useState<string[]>([]);
  const [listDrag, setListDrag] = useState<ListDrag | null>(null);
  const [listSlot, setListSlot] = useState<number | null>(null);
  const toggleFolded = (key: string): void => {
    setFolded((held) =>
      held.includes(key)
        ? held.filter((value) => value !== key)
        : [...held, key]
    );
  };

  const writableTeams = useMemo(
    () => teams.filter((team) => canWriteIssues(workspace?.role, team.role)),
    [teams, workspace?.role]
  );
  const canCreate = writableTeams.length > 0;

  const rows = useMemo(
    () =>
      applyMoves(projects)
        .filter((project) => scopeIncludes?.(project) ?? true)
        .filter((project) =>
          matchesStatusFilter(project, statusFilter, statuses)
        )
        .filter((project) =>
          leadFilter === ''
            ? true
            : leadFilter === NO_LEAD
              ? project.lead_id === null
              : project.lead_id === leadFilter
        )
        .filter((project) =>
          labelFilter === ''
            ? true
            : labelFilter === NO_LABEL
              ? (project.label_ids ?? []).length === 0
              : (project.label_ids ?? []).includes(labelFilter)
        )
        .filter(
          (project) =>
            flagMatches(
              blockedFilter,
              openBlockers(project, projectsById).length > 0
            ) && flagMatches(blockingFilter, heldProjects(project).length > 0)
        )
        .filter((project) => matchesPropertyFilters(project, properties, now))
        .filter((project) => withinClosedWindow(project, closed, now))
        .filter((project) =>
          withinLeadTeams(project, display.lead_team, leadTeamIds)
        ),
    [
      applyMoves,
      projects,
      scopeIncludes,
      projectsById,
      statusFilter,
      statuses,
      leadFilter,
      labelFilter,
      blockedFilter,
      blockingFilter,
      properties,
      closed,
      now,
      display.lead_team,
      leadTeamIds,
    ]
  );

  const sorted = useMemo(() => sortProjects(rows, ordering), [rows, ordering]);

  const endListDrag = (): void => {
    setListDrag(null);
    setListSlot(null);
  };

  const dropInList = (items: ProjectRead[], index: number): void => {
    const moving = listDrag;
    endListDrag();
    if (moving === null) return;
    const placements = manualPlacements(items, moving.projectId, index);
    if (placements === null || placements.length === 0) return;
    for (const placement of placements) {
      const project = rows.find(
        (row) => row.project_id === placement.projectId
      );
      if (project !== undefined)
        moveProject(project, { sort_order: placement.sort_order });
    }
    if (ordering !== 'manual') changeDisplay({ order: 'manual' });
  };
  const loadedGroups = useMemo(
    () =>
      directedGroups(
        groupProjects(sorted, grouping, people, teams, {
          initiatives,
          labels: projectLabels,
          statuses,
          teamIds: leadTeamIds,
        }),
        direction
      ),
    [
      sorted,
      grouping,
      people,
      teams,
      initiatives,
      projectLabels,
      statuses,
      leadTeamIds,
      direction,
    ]
  );
  const canHoldRows = useCallback(
    (group: ProjectGroup): boolean => {
      if (group.kind !== 'status') return true;
      if (statusFilter.length > 0) {
        const status = groupValue(group);
        return statusFilter.some(
          (value) =>
            value === status ||
            (value === group.category &&
              !statuses.some((row) => row.id === value))
        );
      }
      return (
        closed !== 'none' ||
        group.category === undefined ||
        !CLOSED_STATUSES.has(group.category)
      );
    },
    [statusFilter, statuses, closed]
  );
  const groups = useMemo(() => {
    if (!isArriving) return loadedGroups;
    if (subGrouping !== 'none') return [];
    return settledGroups({
      groups: loadedGroups,
      possible: directedGroups(
        groupProjects([], grouping, people, teams, {
          keepEmpty: true,
          statuses,
          teamIds: leadTeamIds,
        }),
        direction
      ).filter(canHoldRows),
      loaded,
      ordering,
    });
  }, [
    isArriving,
    loadedGroups,
    subGrouping,
    grouping,
    people,
    teams,
    statuses,
    leadTeamIds,
    direction,
    canHoldRows,
    loaded,
    ordering,
  ]);
  const columns = useMemo(
    () =>
      layout !== 'board'
        ? []
        : directedGroups(
            groupProjects(sorted, grouping, people, teams, {
              initiatives,
              keepEmpty: true,
              labels: projectLabels,
              statuses,
              teamIds: leadTeamIds,
            }),
            direction
          ).filter((column) => {
            if (display.empty === 'hide' && column.rows.length === 0)
              return false;
            if (
              scopedInitiatives !== undefined &&
              column.kind === 'initiative' &&
              groupValue(column) === 'none' &&
              column.rows.length === 0
            )
              return false;
            return canHoldRows(column);
          }),
    [
      layout,
      sorted,
      grouping,
      people,
      teams,
      initiatives,
      projectLabels,
      leadTeamIds,
      direction,
      display.empty,
      scopedInitiatives,
      statuses,
      canHoldRows,
    ]
  );
  const lanes = useMemo(
    () =>
      layout !== 'board' || subGrouping === 'none'
        ? undefined
        : groupProjects(sorted, subGrouping, people, teams, {
            initiatives,
            labels: projectLabels,
            teamIds: leadTeamIds,
          }),
    [
      layout,
      subGrouping,
      sorted,
      people,
      teams,
      initiatives,
      projectLabels,
      leadTeamIds,
    ]
  );
  const isOpen = useCallback(
    (group: ProjectGroup) =>
      group.kind === 'none' || !folded.includes(group.key),
    [folded]
  );
  const sections = useMemo(
    () =>
      groups.map((group) => ({
        group,
        subs:
          subGrouping === 'none'
            ? null
            : groupProjects(group.rows, subGrouping, people, teams, {
                initiatives,
                labels: projectLabels,
                teamIds: leadTeamIds,
              }).map((sub) => ({ sub, fold: `${group.key}/${sub.key}` })),
      })),
    [
      groups,
      subGrouping,
      people,
      teams,
      initiatives,
      projectLabels,
      leadTeamIds,
    ]
  );
  const { visible, starts } = useMemo(() => {
    const shown: ProjectRead[] = [];
    const at = new Map<string, number>();
    for (const { group, subs } of sections) {
      if (!isOpen(group)) continue;
      if (subs === null) {
        at.set(group.key, shown.length);
        shown.push(...group.rows);
        continue;
      }
      for (const { sub, fold } of subs) {
        if (folded.includes(fold)) continue;
        at.set(fold, shown.length);
        shown.push(...sub.rows);
      }
    }
    return { visible: shown, starts: at };
  }, [sections, isOpen, folded]);

  const onActivate = useCallback(
    (index: number) => {
      const project = visible[index];
      if (project !== undefined) void navigate(projectPath(slug, project));
    },
    [visible, navigate, slug]
  );

  const { activeIndex, setActiveIndex, registerItem } = useListKeyboardNav({
    count: visible.length,
    onActivate,
    resetKey: `${params.toString()}:${folded.join(',')}:${String(rows.length)}`,
    enabled: creating === null && layout === 'list',
  });

  const [bulk, setBulk] = useState<ProjectBulkProperty | null>(null);
  const [deleting, setDeleting] = useState<ProjectRead[] | null>(null);
  const [boardFocus, setBoardFocus] = useState<string | null>(null);
  const selectionOrder = useMemo(() => {
    if (layout === 'list') return visible.map((project) => project.project_id);
    if (layout !== 'board') return [];
    const seen = new Set<string>();
    for (const column of columns)
      for (const project of column.rows) seen.add(project.project_id);
    return [...seen];
  }, [layout, visible, columns]);
  const focusedProjectId =
    layout === 'list'
      ? (visible[activeIndex]?.project_id ?? null)
      : layout === 'board'
        ? boardFocus
        : null;
  const {
    selected: selectedIds,
    toggle: toggleSelected,
    clear: clearSelection,
  } = useProjectSelection({
    order: selectionOrder,
    focusedId: focusedProjectId,
    onFocus: (projectId) => {
      if (layout === 'list')
        setActiveIndex(
          visible.findIndex((project) => project.project_id === projectId)
        );
      else setBoardFocus(projectId);
    },
    enabled:
      creating === null &&
      saving === null &&
      bulk === null &&
      deleting === null &&
      layout !== 'timeline',
  });
  const selectedProjects = useMemo(
    () => rows.filter((project) => selectedIds.has(project.project_id)),
    [rows, selectedIds]
  );
  const { initiatives: bulkInitiatives } = useInitiatives(
    workspaceId,
    selectedIds.size > 0
  );
  const canDelete = (project: ProjectRead): boolean =>
    isTeamAdmin(workspace?.role, undefined) ||
    teams.some(
      (team) =>
        project.team_ids.includes(team.id) &&
        isTeamAdmin(workspace?.role, team.role)
    );
  const plural = (count: number): string =>
    count === 1 ? '1 project' : `${String(count)} projects`;
  const writeBulk: ProjectBulkWrite = (changes) => {
    const allowed = changes.filter(({ project }) =>
      canEditProject(workspace?.role, project, teams)
    );
    if (allowed.length === 0) {
      showErrorToast(
        changes.length === 0
          ? 'Nothing to change.'
          : 'You cannot edit the selected projects.'
      );
      return;
    }
    for (const { project, change } of allowed) moveProject(project, change);
    showToast(`Updated ${plural(allowed.length)}.`);
  };
  const removeProjects = async (targets: ProjectRead[]): Promise<void> => {
    const results = await Promise.allSettled(
      targets.map((project) => deleteProject(workspaceId, project.project_id))
    );
    const done = results.filter(
      (result) => result.status === 'fulfilled'
    ).length;
    invalidateQueries(queryKey);
    clearSelection();
    if (done > 0) showToast(`Deleted ${plural(done)}.`);
    if (done < targets.length)
      showErrorToast(`Could not delete ${plural(targets.length - done)}.`);
  };
  const deletable = selectedProjects.filter(canDelete);
  const archivable = selectedProjects.filter((project) =>
    canEditProject(workspace?.role, project, teams)
  );
  const allArchived =
    archivable.length > 0 &&
    archivable.every((project) => project.archived_at != null);
  const toggleArchived = async (targets: ProjectRead[]): Promise<void> => {
    const restore = targets.every((project) => project.archived_at != null);
    const write = restore ? unarchiveProject : archiveProject;
    const results = await Promise.allSettled(
      targets.map((project) => write(workspaceId, project.project_id))
    );
    const done = results.filter(
      (result) => result.status === 'fulfilled'
    ).length;
    invalidateQueries(queryKey);
    clearSelection();
    if (done > 0)
      showToast(`${restore ? 'Restored' : 'Archived'} ${plural(done)}.`);
    if (done < targets.length)
      showErrorToast(
        `Could not ${restore ? 'restore' : 'archive'} ${plural(targets.length - done)}.`
      );
  };
  useShortcut({
    keys: ARCHIVE_ISSUE_KEYS,
    label: allArchived
      ? 'Restore selected projects'
      : 'Archive selected projects',
    group: 'List',
    enabled: archivable.length > 0 && deleting === null && bulk === null,
    handler: (event) => {
      event?.preventDefault();
      void toggleArchived(archivable);
    },
  });
  useShortcut({
    keys: 'mod+backspace',
    label: 'Delete selected projects',
    group: 'List',
    enabled: deletable.length > 0 && deleting === null && bulk === null,
    handler: (event) => {
      event?.preventDefault();
      setDeleting(deletable);
    },
  });
  const bulkAction = (
    id: ProjectBulkProperty,
    label: string,
    icon: React.ReactNode
  ): BulkBarMenuItem => ({
    id,
    label,
    icon,
    onSelect: () => {
      setBulk(id);
    },
  });
  const bulkActions: BulkBarMenuItem[] = [
    bulkAction('status', 'Status', <LuCircleDashed />),
    bulkAction('lead', 'Lead', <LuUserRound />),
    bulkAction('priority', 'Priority', <LuSignal />),
    bulkAction('target', 'Target date', <LuCalendar />),
    bulkAction('labels', 'Labels', <LuTag />),
    ...(initiativesOn
      ? [bulkAction('initiative', 'Initiative', <LuGoal />)]
      : []),
  ];

  const writeParam = (
    next: URLSearchParams,
    field: FilterField,
    value: string
  ): void => {
    if (value === baseOf(field)) next.delete(field);
    else next.set(field, value);
  };

  const writeProperties = (
    next: URLSearchParams,
    filters: ProjectPropertyFilters
  ): void => {
    for (const key of PROPERTY_FILTER_KEYS) {
      const value = propertyParamText(filters, key);
      const held = propertyParamText(
        base?.properties ?? EMPTY_PROPERTY_FILTERS,
        key
      );
      if (value === held) next.delete(PROPERTY_PARAMS[key]);
      else next.set(PROPERTY_PARAMS[key], value);
    }
  };

  const setProperties = (filters: ProjectPropertyFilters): void => {
    const next = new URLSearchParams(params);
    writeProperties(next, filters);
    setParams(next, { replace: true });
  };

  const setParam = (field: FilterField, value: string): void => {
    const next = new URLSearchParams(params);
    writeParam(next, field, value);
    setParams(next, { replace: true });
  };

  const saveNew = async (details: ViewDetails): Promise<void> => {
    const shareWith = details.shared ? details.teamId : undefined;
    try {
      const created = await createView(workspaceId, {
        name: details.name,
        kind: 'list',
        entity: 'projects',
        filter: savedFilter as unknown as SavedViewFilter,
        projects_display: display,
        ...(shareWith === undefined ? {} : { team_id: shareWith }),
        ...(shareWith === undefined && details.shared ? { shared: true } : {}),
        ...details.look,
      });
      refreshViewLists(workspaceId, details.teamId);
      setSaving(null);
      showToast(`Saved view ${created.name}.`);
      void navigate(viewPath(slug, created.view_id));
    } catch (failure) {
      showErrorToast(errorMessage(failure, 'Could not save the view.'));
    }
  };

  const saveDetails = async (details: ViewDetails): Promise<void> => {
    if (view === undefined) return;
    try {
      await updateView(workspaceId, view.view_id, {
        name: details.name,
        ...details.look,
        ...sharedChange(view, details.shared),
      });
      invalidateQueries(viewKey(workspaceId, view.view_id));
      refreshViewLists(workspaceId, view.team_id ?? undefined);
      setSaving(null);
      showToast('View updated.');
    } catch (failure) {
      showErrorToast(errorMessage(failure, 'Could not update the view.'));
    }
  };

  const saveOver = async (): Promise<void> => {
    if (view === undefined) return;
    setUpdating(true);
    try {
      await updateView(workspaceId, view.view_id, {
        filter: savedFilter as unknown as SavedViewFilter,
        projects_display: display,
      });
      invalidateQueries(viewKey(workspaceId, view.view_id));
      refreshViewLists(workspaceId, view.team_id ?? undefined);
      showToast('View updated.');
    } catch (failure) {
      showErrorToast(errorMessage(failure, 'Could not update the view.'));
    } finally {
      setUpdating(false);
    }
  };

  const discard = (): void => {
    setParams(new URLSearchParams(), { replace: true });
  };

  const toggleStatus = (status: string): void => {
    const held = statusFilter;
    setParam(
      'status',
      orderedStatuses(
        held.includes(status)
          ? held.filter((value) => value !== status)
          : [...held, status]
      ).join(',')
    );
  };

  const hasFilters =
    teamFilter !== '' ||
    statusFilter.length > 0 ||
    leadFilter !== '' ||
    labelFilter !== '' ||
    blockedFilter !== '' ||
    blockingFilter !== '' ||
    customerFilter !== '' ||
    hasPropertyFilters(properties);

  const clearFilters = (): void => {
    const next = new URLSearchParams(params);
    writeParam(next, 'team', '');
    writeParam(next, 'status', '');
    writeParam(next, 'lead', '');
    writeParam(next, 'label', '');
    writeParam(next, 'blocked', '');
    writeParam(next, 'blocking', '');
    writeParam(next, 'customer', '');
    writeProperties(next, EMPTY_PROPERTY_FILTERS);
    next.delete(ROLL_UP_PARAM);
    setParams(next, { replace: true });
  };

  const emptyProjects = (
    <EmptyState
      icon={<LuTarget />}
      message={
        hasFilters
          ? 'No results'
          : (scope?.emptyMessage ??
            'No projects yet. A project is a dated body of work that one or more teams share.')
      }
      action={
        hasFilters ? (
          <EmptyStateButton
            label="Clear filters"
            variant="secondary"
            onClick={clearFilters}
          />
        ) : canCreate ? (
          <EmptyStateButton
            label="New project"
            keys="shift+p"
            onClick={() => {
              setCreating({ preset: { status: 'planned' } });
            }}
          />
        ) : undefined
      }
    />
  );

  useShortcut({
    keys: 'shift+p',
    label: 'New project',
    group: 'Projects',
    enabled: canCreate && creating === null,
    handler: (event) => {
      event?.preventDefault();
      setCreating({ preset: { status: 'planned' } });
    },
  });

  useShortcut({
    keys: SAVE_VIEW_KEYS,
    label: 'Save as view',
    scope: 'page',
    group: 'Projects',
    enabled: scope === undefined && saving === null && creating === null,
    handler: () => {
      setSaving('new');
    },
  });

  useShortcut({
    keys: 'mod+s',
    label: 'Save view changes',
    scope: 'page',
    group: 'Projects',
    enabled: changed && !updating && saving === null,
    handler: (event) => {
      event?.preventDefault();
      void saveOver();
    },
  });

  useShortcut({
    keys: 'mod+b',
    label: 'Toggle list and board',
    group: 'Projects',
    handler: (event) => {
      event?.preventDefault();
      changeDisplay({ layout: layout === 'board' ? 'list' : 'board' });
    },
  });

  useShortcut({
    keys: 'shift+g',
    label: 'Toggle grouping',
    group: 'Projects',
    handler: () => {
      changeDisplay({ group: grouping === 'none' ? 'status' : 'none' });
    },
  });

  const timelineControls = {
    zoom,
    onZoomChange: (value: TimelineZoom) => {
      changeDisplay({ zoom: value });
    },
    onToday: () => {
      timeline.current?.scrollToToday();
    },
    onStep: (step: -1 | 1) => {
      timeline.current?.step(step);
    },
  };
  useTimelineShortcuts({
    ...timelineControls,
    group: 'Projects',
    enabled: layout === 'timeline',
  });

  const statusOptions: ComboboxOption[] = listOrderedProjectStatuses(
    statuses
  ).map((status) => ({
    value: status.id,
    label: status.name,
    icon: <ProjectStatusGlyph status={status.category} color={status.color} />,
  }));
  const leadOptions: ComboboxOption[] = [
    { value: NO_LEAD, label: 'No lead' },
    ...people.map((person) => ({
      value: person.user_id,
      label: personLabel(person),
      icon: (
        <Avatar
          name={personLabel(person)}
          src={personAvatar(person)}
          size="xs"
        />
      ),
      keywords: [person.email],
    })),
  ];
  const labelOptions: ComboboxOption[] = [
    { value: NO_LABEL, label: 'No labels' },
    ...projectLabels.map((label) => ({
      value: label.id,
      label: label.name,
      icon: (
        <span
          aria-hidden="true"
          className="h-2 w-2 shrink-0 rounded-full"
          style={{ backgroundColor: label.color }}
        />
      ),
    })),
  ];
  const customerOptions: ComboboxOption[] = [
    { value: NO_CUSTOMER, label: 'No customer' },
    {
      value: IMPORTANT_CUSTOMER,
      label: 'Important request',
      icon: <LuCircleAlert className="h-3.5 w-3.5 text-warning" />,
    },
    ...customers.map((customer) => ({
      value: customer.customer_id,
      label: customer.name,
      icon: <LuBuilding2 className="h-3.5 w-3.5 text-text-muted" />,
    })),
  ];
  const teamOptions: ComboboxOption[] = teamTree(teams).map(
    ({ team, nested, parentName }) => ({
      value: team.key_prefix,
      label: team.name,
      icon: <TeamKey keyPrefix={team.key_prefix} />,
      indent: nested,
      ...(parentName === undefined ? {} : { keywords: [parentName] }),
    })
  );

  const initialTeamIds =
    filteredTeam !== undefined && writableTeams.includes(filteredTeam)
      ? [filteredTeam.id]
      : writableTeams[0] === undefined
        ? []
        : [writableTeams[0].id];

  const isReading =
    teamsError === null && (isResolvingTeams || isLoading) && rows.length === 0;
  const showSkeleton =
    isReading ||
    (statusesLoading && (grouping === 'status' || statusFilter.length > 0)) ||
    (isArriving && layout !== 'board' && groups.length === 0);

  const saveBar = !changed ? null : (
    <div
      role="region"
      aria-label="Unsaved view changes"
      className="flex w-full flex-wrap items-center gap-2 rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs"
    >
      <span
        aria-hidden="true"
        className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent"
      />
      <span className="text-text-muted">Unsaved changes</span>
      <span className="flex-1" />
      <Button size="sm" variant="ghost" onClick={discard}>
        Discard
      </Button>
      <Button
        size="sm"
        variant="ghost"
        onClick={() => {
          setSaving('new');
        }}
      >
        Save as new
      </Button>
      <Button
        size="sm"
        variant="primary"
        disabled={updating}
        onClick={() => void saveOver()}
      >
        Save
      </Button>
    </div>
  );

  return (
    <Shell
      title={view?.name ?? 'Projects'}
      {...(leading === undefined ? {} : { leading })}
      {...(view === undefined
        ? {}
        : {
            titleAccessory: (
              <FavoriteButton
                workspaceId={workspaceId}
                kind="view"
                targetId={view.view_id}
                title={view.name}
              />
            ),
          })}
      flush
      actions={
        <div className="flex items-center gap-1.5">
          {scope?.actions}
          {scope !== undefined ? null : view === undefined ? (
            <Button
              size="sm"
              variant="ghost"
              className="gap-1.5"
              title={saveViewTitle()}
              onClick={() => {
                setSaving('new');
              }}
            >
              <LuBookmarkPlus aria-hidden="true" className="h-3.5 w-3.5" />
              <span className="max-sm:sr-only">Save as view</span>
            </Button>
          ) : (
            <>
              <ViewSubscribeButton workspaceId={workspaceId} view={view} />
              <IconButton
                label="Edit view details"
                size="sm"
                onClick={() => {
                  setSaving('details');
                }}
              >
                <LuPencil aria-hidden="true" className="h-3.5 w-3.5" />
              </IconButton>
            </>
          )}
          {canCreate && (
            <Button
              variant="primary"
              size="sm"
              onClick={() => {
                setCreating({ preset: { status: 'planned' } });
              }}
            >
              <LuPlus aria-hidden="true" />
              <span className="max-sm:sr-only">New project</span>
            </Button>
          )}
        </div>
      }
      toolbar={
        <div className="flex flex-wrap items-center gap-1.5">
          {teamTabsShown && filteredTeam !== undefined && (
            <TeamTabs
              slug={slug}
              keyPrefix={filteredTeam.key_prefix}
              teamId={filteredTeam.id}
              current="projects"
            />
          )}
          <FilterRow>
            <LuListFilter
              aria-hidden="true"
              className="mr-0.5 h-3.5 w-3.5 text-text-faint"
            />
            <FilterButton
              field="Status"
              multiple
              options={statusOptions}
              selected={statusFilter}
              onSelect={toggleStatus}
            />
            <FilterButton
              field="Lead"
              options={leadOptions}
              selected={leadFilter === '' ? [] : [leadFilter]}
              onSelect={(value) => {
                setParam('lead', value === leadFilter ? '' : value);
              }}
            />
            <FilterButton
              field="Labels"
              options={labelOptions}
              selected={labelFilter === '' ? [] : [labelFilter]}
              onSelect={(value) => {
                setParam('label', value === labelFilter ? '' : value);
              }}
            />
            {customersShown && (
              <FilterButton
                field="Customer"
                options={customerOptions}
                selected={customerFilter === '' ? [] : [customerFilter]}
                onSelect={(value) => {
                  setParam('customer', value === customerFilter ? '' : value);
                }}
              />
            )}
            <FilterButton
              field="Team"
              options={teamOptions}
              selected={teamFilter === '' ? [] : [teamFilter]}
              onSelect={(value) => {
                const next = new URLSearchParams(params);
                writeParam(next, 'team', value === teamFilter ? '' : value);
                next.delete(ROLL_UP_PARAM);
                setParams(next, { replace: true });
              }}
            />
            <FilterButton
              field="Blocked"
              options={FLAG_OPTIONS}
              selected={blockedFilter === '' ? [] : [blockedFilter]}
              onSelect={(value) => {
                setParam('blocked', value === blockedFilter ? '' : value);
              }}
            />
            <FilterButton
              field="Blocking"
              options={FLAG_OPTIONS}
              selected={blockingFilter === '' ? [] : [blockingFilter]}
              onSelect={(value) => {
                setParam('blocking', value === blockingFilter ? '' : value);
              }}
            />
            <ProjectPropertyFilterBar
              filters={properties}
              people={people}
              onChange={setProperties}
            />
            {filteredTeam !== undefined && subTeams.length > 0 && (
              <SubTeamToggle rollUp={rollUp} onToggle={toggleRollUp} />
            )}
            {hasFilters && (
              <Button variant="ghost" size="sm" onClick={clearFilters}>
                <LuX aria-hidden="true" />
                Clear
              </Button>
            )}
          </FilterRow>
          <div className="ml-auto flex items-center gap-1">
            <ProjectsDisplayMenu
              layout={layout}
              onLayoutChange={(value) => {
                changeDisplay({ layout: value });
              }}
              grouping={grouping}
              onGroupingChange={(value) => {
                changeDisplay({ group: value });
              }}
              direction={direction}
              onDirectionChange={(value) => {
                changeDisplay({ direction: value });
              }}
              {...(layout !== 'timeline'
                ? {
                    rows: display.rows,
                    onRowsChange: (value: ProjectGrouping) => {
                      changeDisplay({ rows: value });
                    },
                  }
                : {})}
              ordering={ordering}
              onOrderingChange={(value) => {
                changeDisplay({ order: value });
              }}
              closed={closed}
              onClosedChange={(value) => {
                changeDisplay({ closed: value });
              }}
              archived={showArchived}
              onArchivedChange={(value) => {
                const next = new URLSearchParams(params);
                if (value) next.set(ARCHIVED_PARAM, '1');
                else next.delete(ARCHIVED_PARAM);
                setParams(next, { replace: true });
              }}
              {...(filteredTeam === undefined
                ? {}
                : {
                    leadTeam: display.lead_team,
                    onLeadTeamChange: (value: LeadTeamChoice) => {
                      changeDisplay({ lead_team: value });
                    },
                  })}
              {...(layout === 'board'
                ? {
                    empty: display.empty,
                    onEmptyChange: (value: EmptyColumnsChoice) => {
                      changeDisplay({ empty: value });
                    },
                  }
                : {})}
              {...(layout === 'timeline'
                ? {
                    zoom,
                    onZoomChange: timelineControls.onZoomChange,
                    dependencies: display.dependencies,
                    onDependenciesChange: (value: DependencyLinesChoice) => {
                      changeDisplay({ dependencies: value });
                    },
                  }
                : {})}
              columns={shownColumns}
              onColumnsChange={(value: ProjectColumn[]) => {
                changeDisplay({ columns: columnValue(value) });
              }}
              {...(layout === 'timeline'
                ? { chips: TIMELINE_PROJECT_COLUMNS }
                : {})}
              onReset={reset}
              defaultActions={
                scope === undefined ? defaultActionsFor(display) : undefined
              }
              customerOrdering={customersShown}
            />
            {layout === 'timeline' && (
              <TimelineControls {...timelineControls} />
            )}
          </div>
          {saveBar}
        </div>
      }
    >
      {teamsError !== null && (
        <div className="px-4 pt-3 lg:px-6">
          <ErrorAlert
            message={errorMessage(
              teamsError,
              'Could not load teams. Try again shortly.'
            )}
          />
        </div>
      )}
      {error !== null && error !== undefined && (
        <div className="px-4 pt-3 lg:px-6">
          <LoadError
            message={errorMessage(
              error,
              'Could not load projects. Try again shortly.'
            )}
            onRetry={refetch}
          />
        </div>
      )}
      {layout === 'list' ? (
        <div
          className={cn(
            PROJECT_LIST_CONTAINER,
            'min-h-0 flex-1 overflow-y-auto'
          )}
        >
          <div
            role="presentation"
            style={projectGridTracks(shownColumns)}
            className={cn(
              PROJECT_GRID,
              'sticky top-0 z-20 h-8 border-b border-line bg-bg px-4 text-2xs font-medium tracking-wide text-text-faint uppercase lg:px-6'
            )}
          >
            <span>Name</span>
            {gridColumns(shownColumns).map((column) => (
              <span key={column} className={HEADER_CLASSES[column]}>
                {column === 'priority' ? (
                  <span className="sr-only">
                    {PROJECT_COLUMN_LABELS.priority}
                  </span>
                ) : column === 'progress' ? (
                  <span className="hidden @min-[40rem]:inline">
                    {PROJECT_COLUMN_LABELS.progress}
                  </span>
                ) : (
                  HEADER_LABELS[column]
                )}
              </span>
            ))}
          </div>
          {showSkeleton ? (
            <SkeletonRows label="Loading projects" />
          ) : rows.length === 0 && error == null && teamsError === null ? (
            emptyProjects
          ) : (
            <>
              {sections.map(({ group, subs }) => {
                const open = isOpen(group);
                const statusPreset =
                  group.kind === 'status' ? groupPatch(group) : null;
                const list = (
                  items: ProjectRead[],
                  start: number,
                  key: string
                ): React.ReactElement => {
                  const dragging =
                    listDrag?.list === key ? listDrag.projectId : null;
                  const others = items.filter(
                    (project) => project.project_id !== dragging
                  );
                  const marker =
                    dragging === null || listSlot === null
                      ? undefined
                      : (others[listSlot]?.project_id ?? null);
                  const placeholder = (
                    <li
                      key="drop-placeholder"
                      aria-hidden="true"
                      className="h-11 border-b border-dashed border-accent bg-accent-soft/40"
                    />
                  );
                  return (
                    <ul
                      onDragOver={(event) => {
                        if (dragging === null) return;
                        event.preventDefault();
                        event.dataTransfer.dropEffect = 'move';
                        const next = slotIndex(
                          event.currentTarget,
                          dragging,
                          event.clientY
                        );
                        if (next !== listSlot) setListSlot(next);
                      }}
                      onDragLeave={(event) => {
                        if (
                          dragging !== null &&
                          !event.currentTarget.contains(
                            event.relatedTarget as Node
                          )
                        )
                          setListSlot(null);
                      }}
                      onDrop={(event) => {
                        if (dragging === null) return;
                        event.preventDefault();
                        dropInList(
                          items,
                          listSlot ??
                            slotIndex(
                              event.currentTarget,
                              dragging,
                              event.clientY
                            )
                        );
                      }}
                    >
                      {items.map((project, index) => {
                        const position = start + index;
                        return (
                          <React.Fragment key={project.project_id}>
                            {marker === project.project_id && placeholder}
                            <ProjectRow
                              project={project}
                              slug={slug}
                              workspaceId={workspaceId}
                              teams={teams}
                              people={people}
                              projectLabels={projectLabels}
                              initiatives={initiativesById}
                              byId={projectsById}
                              shown={shownColumns}
                              workspaceRole={workspace?.role}
                              isActive={position === activeIndex}
                              rowRef={registerItem(position)}
                              onPointerEnter={() => {
                                setActiveIndex(position);
                              }}
                              refreshKey={queryKey}
                              dragging={dragging === project.project_id}
                              onDragStart={(event) => {
                                event.dataTransfer.effectAllowed = 'move';
                                event.dataTransfer.setData(
                                  'text/plain',
                                  project.name
                                );
                                setListDrag({
                                  projectId: project.project_id,
                                  list: key,
                                });
                              }}
                              onDragEnd={endListDrag}
                              selected={selectedIds.has(project.project_id)}
                              selecting={selectedIds.size > 0}
                              onSelect={(range) => {
                                toggleSelected(project.project_id, range);
                              }}
                            />
                          </React.Fragment>
                        );
                      })}
                      {marker === null && placeholder}
                    </ul>
                  );
                };
                return (
                  <section key={group.key} aria-label={group.label}>
                    {group.kind !== 'none' && (
                      <div className="group/header sticky top-8 z-10 flex h-9 items-center gap-2 border-b border-line bg-surface px-4 transition-colors duration-100 hover:bg-raised lg:px-6">
                        <button
                          type="button"
                          aria-expanded={open}
                          data-hover="parent"
                          onClick={() => {
                            toggleFolded(group.key);
                          }}
                          className="flex min-w-0 flex-1 items-center gap-2 text-left text-sm font-medium text-text focus-visible:ring-1 focus-visible:ring-accent focus-visible:outline-none"
                        >
                          <LuChevronRight
                            aria-hidden="true"
                            className={cn(
                              'h-3.5 w-3.5 text-text-faint transition-transform duration-100',
                              open && 'rotate-90'
                            )}
                          />
                          <ProjectGroupGlyph group={group} teams={teams} />
                          <span className="truncate">{group.label}</span>
                          <span className="text-xs font-normal text-text-faint tabular-nums">
                            {String(group.rows.length)}
                          </span>
                        </button>
                        {canCreate && statusPreset !== null && (
                          <IconButton
                            label={`New ${group.label.toLowerCase()} project`}
                            size="sm"
                            className="opacity-0 group-hover/header:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100"
                            onClick={() => {
                              setCreating({ preset: statusPreset });
                            }}
                          >
                            <LuPlus className="h-3.5 w-3.5" />
                          </IconButton>
                        )}
                      </div>
                    )}
                    {open &&
                      (subs === null
                        ? list(
                            group.rows,
                            starts.get(group.key) ?? 0,
                            group.key
                          )
                        : subs.map(({ sub, fold }) => {
                            const subOpen = !folded.includes(fold);
                            return (
                              <section
                                key={fold}
                                aria-label={`${group.label}, ${sub.label}`}
                              >
                                <button
                                  type="button"
                                  aria-expanded={subOpen}
                                  onClick={() => {
                                    toggleFolded(fold);
                                  }}
                                  className="flex h-8 w-full min-w-0 items-center gap-2 border-b border-line bg-bg pr-4 pl-8 text-left text-xs font-medium text-text-muted transition-colors duration-100 hover:bg-surface focus-visible:ring-1 focus-visible:ring-accent focus-visible:outline-none focus-visible:ring-inset lg:pr-6 lg:pl-10"
                                >
                                  <LuChevronRight
                                    aria-hidden="true"
                                    className={cn(
                                      'h-3 w-3 text-text-faint transition-transform duration-100',
                                      subOpen && 'rotate-90'
                                    )}
                                  />
                                  <ProjectGroupGlyph
                                    group={sub}
                                    teams={teams}
                                  />
                                  <span className="truncate">{sub.label}</span>
                                  <span className="font-normal text-text-faint tabular-nums">
                                    {String(sub.rows.length)}
                                  </span>
                                </button>
                                {subOpen &&
                                  list(sub.rows, starts.get(fold) ?? 0, fold)}
                              </section>
                            );
                          }))}
                  </section>
                );
              })}
              {isArriving && (
                <SkeletonRows
                  key={String(visible.length)}
                  label="Loading more projects"
                />
              )}
            </>
          )}
        </div>
      ) : showSkeleton ? (
        <SkeletonRows label="Loading projects" />
      ) : layout === 'board' ? (
        <ProjectsBoard
          columns={columns}
          lanes={lanes}
          grouping={grouping}
          projects={rows}
          shown={shownColumns}
          slug={slug}
          workspaceId={workspaceId}
          teams={teams}
          people={people}
          projectLabels={projectLabels}
          initiatives={initiativesById}
          workspaceRole={workspace?.role}
          onMove={moveProject}
          ordering={ordering}
          onOrderingChange={(value) => {
            changeDisplay({ order: value });
          }}
          selected={selectedIds}
          focusedId={boardFocus}
          onToggleSelect={toggleSelected}
          onFocusProject={setBoardFocus}
          createIn={(column) => {
            if (!canCreate) return undefined;
            if (column.kind === 'team') {
              const teamId = groupValue(column);
              if (!writableTeams.some((team) => team.id === teamId))
                return undefined;
              return () => {
                setCreating({ preset: {}, teamIds: [teamId] });
              };
            }
            const preset = groupPatch(column);
            if (preset === null) return undefined;
            return () => {
              setCreating({ preset });
            };
          }}
        />
      ) : rows.length === 0 && error == null && teamsError === null ? (
        emptyProjects
      ) : (
        <ProjectTimeline
          ref={timeline}
          groups={groups}
          projects={sorted}
          slug={slug}
          workspaceId={workspaceId}
          teams={teams}
          people={people}
          workspaceRole={workspace?.role}
          zoom={zoom}
          showDependencies={display.dependencies === 'show'}
          columns={shownColumns}
          folded={folded}
          onToggleGroup={toggleFolded}
          refreshKey={queryKey}
          listLabel="Projects on the timeline"
          testId="projects-timeline"
        />
      )}

      {!isReading && (
        <ListEndFoot
          hasMore={hasMore}
          isFetching={isPaging}
          error={pageError}
          onLoadMore={loadMore}
          loadedCount={projects.length}
          noun="projects"
        />
      )}

      {creating !== null && (
        <CreateProjectDialog
          workspaceId={workspaceId}
          teams={writableTeams}
          initialTeamIds={creating.teamIds ?? initialTeamIds}
          initialStatus={creating.preset.status ?? 'planned'}
          {...(creating.preset.status_id === undefined
            ? {}
            : { initialStatusId: creating.preset.status_id })}
          preset={scopedPreset(creating.preset, scope)}
          onClose={() => {
            setCreating(null);
          }}
          onCreated={(project) => {
            setCreating(null);
            invalidateQueries(queryKey);
            scope?.onCreated?.();
            void navigate(projectPath(slug, project));
          }}
        />
      )}
      {saving === 'new' && (
        <SaveViewDialog
          open
          onClose={() => {
            setSaving(null);
          }}
          title={view === undefined ? 'Save view' : 'Save as new view'}
          teams={teams}
          initialTeamId={filteredTeam?.id}
          canShareWorkspace={workspace?.role !== 'guest'}
          initialName={view === undefined ? '' : `${view.name} copy`}
          {...(view === undefined
            ? {}
            : {
                initialLook: {
                  icon: view.icon ?? null,
                  color: view.color ?? null,
                  description: view.description ?? null,
                },
              })}
          onSave={saveNew}
        />
      )}
      {saving === 'details' && view !== undefined && (
        <SaveViewDialog
          open
          onClose={() => {
            setSaving(null);
          }}
          title="Edit view"
          teams={teams}
          detailsOnly
          {...viewVisibility(view, user?.id, workspace?.role)}
          submitLabel="Save changes"
          initialName={view.name}
          initialLook={{
            icon: view.icon ?? null,
            color: view.color ?? null,
            description: view.description ?? null,
          }}
          onSave={saveDetails}
        />
      )}
      {bulk !== null && selectedProjects.length > 0 && (
        <ProjectBulkCommand
          property={bulk}
          projects={selectedProjects}
          people={people}
          projectLabels={projectLabels}
          initiatives={bulkInitiatives}
          onWrite={writeBulk}
          onClose={() => {
            setBulk(null);
          }}
        />
      )}
      {deleting !== null && (
        <ConfirmDeleteProjectsDialog
          projects={deleting}
          onClose={() => {
            setDeleting(null);
          }}
          onConfirm={() => removeProjects(deleting)}
        />
      )}
      {layout !== 'timeline' && (
        <BulkBar
          count={selectedProjects.length}
          label="Selected projects"
          actions={bulkActions}
          archived={allArchived}
          onArchive={
            archivable.length > 0
              ? () => {
                  void toggleArchived(archivable);
                }
              : undefined
          }
          onDelete={
            deletable.length > 0
              ? () => {
                  setDeleting(deletable);
                }
              : undefined
          }
          onClear={clearSelection}
        />
      )}
    </Shell>
  );
};

export default Projects;
