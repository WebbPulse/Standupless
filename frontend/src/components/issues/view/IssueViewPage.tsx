/**
 * An issue list or board as a page: the shell, the filter bar, the display
 * menu, the saved view controls and the view itself. The filters and display
 * live in the URL on top of a base, the page's defaults or a saved view's
 * own settings, so a link reproduces what is on screen and the saved view
 * controls know whether anything changed.
 *
 * Composing a view is this same page: a new view opens it over every team
 * with the save bar showing, and a saved view opens it over its own settings,
 * so the list updates live as the filters change and the save bar offers to
 * keep, fork or discard the change. Any other list can be saved as a view.
 *
 * A team's own list and board may open over the team's default display
 * instead of the built-in one. An admin keeps what is on screen as that
 * default from the display menu, and everyone else puts their changes back
 * to it with Reset to default.
 */

import type React from 'react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import { invalidateQueries, usePolledQuery } from '@webbpulse/api-client/react';
import {
  LuBookmarkPlus,
  LuChartBar,
  LuLayers,
  LuPencil,
  LuPlus,
} from 'react-icons/lu';
import { useNavigate, useSearchParams } from 'react-router-dom';
import type { IssueListFilters, OrderedIssueRead } from '../../../api/issues';
import {
  VIEW_COLORS,
  createView,
  listViews,
  updateView,
  type SavedViewDisplayRead,
  type SavedViewLook,
  type ViewColor,
} from '../../../api/views';
import { useAuth } from '../../../hooks/useAuth';
import { useCreateIssue } from '../../../hooks/useCreateIssue';
import { useIssueCollection } from '../../../hooks/useIssueCollection';
import {
  useInsightsPlacement,
  type InsightsPlacement,
} from '../../../hooks/useInsightsPlacement';
import { useIssueContext } from '../../../hooks/useIssueContext';
import { useStatusesFirst } from '../../../hooks/useStatusesFirst';
import { useGroupStatuses } from '../../../hooks/useGroupStatuses';
import {
  legacyFoldsKey,
  takeLegacyFolds,
  useListFolds,
} from '../../../hooks/useListFolds';
import { displayKeys, useShortcut } from '../../../hooks/useShortcuts';
import { useWorkspace } from '../../../hooks/useWorkspace';
import { useOffline } from '../../../hooks/useOffline';
import { isFeatureOn } from '../../../lib/features';
import { useCustomerRequestMap } from '../../../hooks/useCustomerRequestMap';
import { useCustomerFields } from '../../../hooks/useCustomerFields';
import { useCustomers } from '../../../hooks/useCustomers';
import {
  releaseContext,
  useReleaseIndex,
} from '../../../hooks/useReleaseIndex';
import { cn, Input, Textarea } from '@webbpulse/ui';
import { errorMessage } from '../../../lib/errors';
import { FOCUS_SAVE_REFUSED } from '../../../lib/focusGrouping';
import {
  INSIGHTS_PANEL_KEYS,
  insightsFilters,
  narrowTo,
} from '../../../lib/insights';
import { widgetSourceFor } from '../../../lib/dashboards';
import {
  groupFieldsFor,
  filterFieldsFor,
  namedTeamIds,
  parseViewState,
  sameViewState,
  sharedChange,
  showsCustomerProperties,
  stateToViewBody,
  stateToViewDisplay,
  stateToViewFilter,
  usesFocusGrouping,
  viewStateQuery,
  viewVisibility,
  writeViewState,
  type FilterField,
  type ViewState,
} from '../../../lib/issueView';
import { withGroupTotals } from '../../../lib/groupTotals';
import {
  pagesByStatusGroup,
  statusGroupPlan,
  viewGroupsByStatus,
} from '../../../lib/statusGroupLoading';
import { viewPath, viewsPath } from '../../../lib/paths';
import { canWriteIssues } from '../../../lib/capabilities';
import { isRetired, teamFilterTeams } from '../../../lib/teamRetirement';
import ShareButton from '../../access/ShareButton';
import ExportCsvButton from '../export/ExportCsvButton';
import { viewKey, viewsKey } from '../../../lib/queryKeys';
import { useFirstPageGate } from '../../../lib/secondaryReads';
import { showErrorToast, showToast } from '../../../lib/toast';
import { estimateOptionsOf } from '../../../lib/validation';
import type { StatusCategory, StatusRead, TeamRead } from '../../../types/Api';
import Button, { IconButton } from '../../ui/button';
import FavoriteButton from '../../ui/FavoriteButton';
import ViewSubscribeButton from './ViewSubscribeButton';
import ViewHeaderMenu from '../../views/ViewOwnerActions';
import Dialog from '../../ui/dialog';
import { TOOLBAR_ROW_HEIGHT } from '../../ui/skeleton';
import { Menu, MenuItem, MenuLabel } from '../../ui/menu';
import { Popover } from '../../ui/popover';
import { Select } from '../../ui/select';
import ViewIcon, {
  VIEW_COLOR_HEX,
  VIEW_ICON_NAMES,
} from '../../views/ViewIcon';
import WorkspaceShell from '../../workspace/WorkspaceShell';
import DisplayMenu from './DisplayMenu';
import { FilterButton, FilterChips } from './FilterBar';
import InsightsPanel, { type InsightsDefaultControl } from './InsightsPanel';
import IssueListView from './IssueListView';
import { LOOKUP_POLL_MS } from '../../../lib/polling';
import { ViewReadArraySchema } from '../../../api/derivedSchemas';

/** Clears every cached views list, so each surface listing views re-reads. */
export const refreshViewLists = (
  workspaceId: string,
  teamId?: string
): void => {
  invalidateQueries([
    viewsKey(workspaceId, 'mine', ''),
    viewsKey(workspaceId, 'team', ''),
    viewsKey(workspaceId, 'workspace', ''),
    viewsKey(workspaceId, 'all', ''),
    ...(teamId === undefined ? [] : [viewsKey(workspaceId, 'team', teamId)]),
  ]);
};

/** The workspace, as the location a view can be filed under instead of a team. */
const WORKSPACE = '';

/** The statuses of a list that names no single team. */
const NO_STATUSES: readonly StatusRead[] = [];

/** What the save dialog hands back: the view's name, look and where it is filed. */
export interface ViewDetails {
  name: string;
  look: SavedViewLook;
  /** The team the view runs over and is filed under, or undefined for the workspace. */
  teamId?: string | undefined;
  /** True for a view everyone at its location sees, false for the caller's own. */
  shared: boolean;
}

/** The keys that save the list or board in view as a new view, Option or Alt+V as in Linear. */
export const SAVE_VIEW_KEYS = 'alt+v';

/** The Save as view button's tooltip, naming its key. */
export const saveViewTitle = (): string =>
  `Save as view (${displayKeys(SAVE_VIEW_KEYS)[0] ?? ''})`;

/** Props for SaveViewDialog. */
export interface SaveViewDialogProps {
  open: boolean;
  onClose: () => void;
  title?: string;
  /** The teams a view can be filed under, besides the workspace. */
  teams: TeamRead[];
  /** The location the dialog starts on. */
  initialTeamId?: string | undefined;
  initialName?: string;
  initialLook?: SavedViewLook;
  /** False for a guest, who may keep a view to themselves but not share it with the workspace. */
  canShareWorkspace?: boolean;
  /** True to edit only the name, look and description of a view that already exists. */
  detailsOnly?: boolean;
  /** Whether the view starts shared, for an existing view whose visibility can move. */
  initialShared?: boolean;
  /** True when an existing view without a team may move between the caller and the workspace. */
  rescopable?: boolean;
  submitLabel?: string;
  onSave: (details: ViewDetails) => Promise<void>;
}

/**
 * Names a view, picks its icon and color, describes it, and files it under the
 * workspace or a team, kept to the caller or shared with everyone there.
 */
export const SaveViewDialog: React.FC<SaveViewDialogProps> = ({
  open,
  onClose,
  title = 'Save view',
  teams,
  initialTeamId,
  initialName = '',
  initialLook = {},
  canShareWorkspace = true,
  detailsOnly = false,
  initialShared = false,
  rescopable = false,
  submitLabel = 'Save view',
  onSave,
}) => {
  const [name, setName] = useState(initialName);
  const [icon, setIcon] = useState(initialLook.icon ?? 'layers');
  const [color, setColor] = useState<ViewColor | null>(
    initialLook.color ?? null
  );
  const [description, setDescription] = useState(initialLook.description ?? '');
  const [location, setLocation] = useState(initialTeamId ?? WORKSPACE);
  const [shared, setShared] = useState(initialShared);
  const [busy, setBusy] = useState(false);
  const trimmed = name.trim();
  const locationName =
    location === WORKSPACE
      ? 'the workspace'
      : (teams.find((team) => team.id === location)?.name ?? 'the team');
  const sharable = location !== WORKSPACE || canShareWorkspace;
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={title}
      description="Saves these filters and display options as a view you can return to."
      size="md"
    >
      <form
        className="flex flex-col gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          if (trimmed === '' || busy) return;
          setBusy(true);
          const note = description.trim();
          void onSave({
            name: trimmed,
            look: {
              icon,
              color,
              description: note === '' ? null : note,
            },
            teamId: location === WORKSPACE ? undefined : location,
            shared: detailsOnly
              ? rescopable
                ? shared
                : initialShared
              : sharable && shared,
          }).finally(() => {
            setBusy(false);
          });
        }}
      >
        <div className="flex items-center gap-2">
          <Popover
            label="View icon"
            contentClassName="w-64 p-2"
            trigger={(props) => (
              <button
                type="button"
                {...props}
                aria-label="View icon and color"
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded-sm border border-line-strong hover:bg-raised focus-visible:outline-2 focus-visible:outline-accent"
              >
                <ViewIcon icon={icon} color={color} className="h-4 w-4" />
              </button>
            )}
          >
            <div
              className="grid grid-cols-7 gap-1"
              role="group"
              aria-label="Icon"
            >
              {VIEW_ICON_NAMES.map((item) => (
                <button
                  key={item}
                  type="button"
                  aria-label={item}
                  aria-pressed={item === icon}
                  onClick={() => {
                    setIcon(item);
                  }}
                  className={cn(
                    'flex h-7 w-7 items-center justify-center rounded-sm hover:bg-raised',
                    item === icon && 'bg-raised ring-1 ring-accent'
                  )}
                >
                  <ViewIcon icon={item} color={color} className="h-3.5 w-3.5" />
                </button>
              ))}
            </div>
            <div
              className="mt-2 flex flex-wrap gap-1.5 border-t border-line pt-2"
              role="group"
              aria-label="Color"
            >
              {VIEW_COLORS.map((item) => (
                <button
                  key={item}
                  type="button"
                  aria-label={item}
                  aria-pressed={item === color}
                  onClick={() => {
                    setColor(item === color ? null : item);
                  }}
                  className={cn(
                    'h-5 w-5 rounded-full ring-offset-1 ring-offset-overlay transition-transform duration-100 hover:scale-110',
                    item === color && 'ring-2 ring-accent'
                  )}
                  style={{ backgroundColor: VIEW_COLOR_HEX[item] }}
                />
              ))}
            </div>
          </Popover>
          <Input
            aria-label="View name"
            placeholder="View name"
            autoFocus
            maxLength={120}
            value={name}
            onChange={(event) => {
              setName(event.target.value);
            }}
          />
        </div>
        <Textarea
          aria-label="Description"
          placeholder="Description (optional)"
          maxLength={500}
          className="min-h-16"
          value={description}
          onChange={(event) => {
            setDescription(event.target.value);
          }}
        />
        {detailsOnly && rescopable && (
          <div className="flex flex-wrap items-center gap-2 text-xs text-text-muted">
            <Select
              aria-label="Visibility"
              value={shared ? 'shared' : 'personal'}
              className="w-auto"
              onChange={(event) => {
                setShared(event.target.value === 'shared');
              }}
            >
              <option value="personal">Only me</option>
              <option value="shared">Everyone in the workspace</option>
            </Select>
          </div>
        )}
        {!detailsOnly && (
          <div className="flex flex-wrap items-center gap-2 text-xs text-text-muted">
            <Select
              aria-label="Location"
              value={location}
              className="w-auto"
              onChange={(event) => {
                setLocation(event.target.value);
              }}
            >
              <option value={WORKSPACE}>Workspace</option>
              {teams.map((team) => (
                <option key={team.id} value={team.id}>
                  {team.name}
                </option>
              ))}
            </Select>
            <Select
              aria-label="Visibility"
              value={sharable && shared ? 'shared' : 'personal'}
              className="w-auto"
              disabled={!sharable}
              onChange={(event) => {
                setShared(event.target.value === 'shared');
              }}
            >
              <option value="personal">Only me</option>
              <option value="shared">{`Everyone in ${locationName}`}</option>
            </Select>
          </div>
        )}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="submit"
            variant="primary"
            size="sm"
            disabled={trimmed === '' || busy}
          >
            {submitLabel}
          </Button>
        </div>
      </form>
    </Dialog>
  );
};

/** Props for IssueViewPage. */
export interface IssueViewPageProps {
  workspaceId: string;
  slug: string;
  title: ReactNode;
  leading?: ReactNode;
  /** Controls at the start of the toolbar, such as a team's tabs. */
  tabs?: ReactNode;
  /** Names what the rows belong to, for the read's key. */
  scopeKey: string;
  /** The fixed part of the query, such as the team. */
  scope: IssueListFilters;
  /** The teams whose issues can appear. */
  teams: TeamRead[];
  /** The settings the page opens with before the URL changes anything. */
  base: ViewState;
  /** The saved view this page runs, when it runs one. */
  view?: SavedViewDisplayRead | undefined;
  /**
   * True for a view being composed and not yet saved: the save bar shows from
   * the start and Discard leaves for the views index.
   */
  composing?: boolean;
  canEdit: boolean;
  /** The team new issues and shared views belong to, when there is one. */
  homeTeam?: TeamRead | undefined;
  emptyMessage?: string;
  /** Filter fields the scope already fixes, left out of the Filter menu. */
  hideFilterFields?: FilterField[];
  /**
   * True for an archive, which lists archived issues alone: nothing is filed
   * into it, shared or saved as a view, and the archived toggle has no say.
   */
  archive?: boolean;
  /** A control right after the title, such as the team's favorite star. */
  titleAccessory?: React.ReactNode;
  /**
   * Keeps or drops the team default display, offered where `base` is a
   * team's default and the caller administers that team.
   */
  teamDefault?: TeamDefaultControl | undefined;
  /**
   * The status categories the scope covers, so status groups and board
   * columns it cannot fill stay hidden. Left out, every category shows.
   */
  statusCategories?: readonly StatusCategory[] | undefined;
  /** A notice above the list, such as the banner of a retired team. */
  notice?: ReactNode;
  /** True on My issues > Assigned, the one list that offers the Focus grouping. */
  focusGrouping?: boolean;
  /** Positions by issue id the manual ordering follows, such as a key list's order. */
  rank?: ReadonlyMap<string, number> | undefined;
  /**
   * The scope a new view saves over, when it differs from the one the page
   * reads under, such as the issue ids a one-off key list resolved to.
   */
  saveScope?: IssueListFilters | undefined;
  /** Told the rows each settled read holds, for a page that labels or orders by them. */
  onRowsRead?: ((issues: readonly OrderedIssueRead[]) => void) | undefined;
  /** Muted text after each list row's title, such as the caller's latest action on it. */
  rowNote?: ((issue: OrderedIssueRead) => ReactNode) | undefined;
  /** What the list shows below its last row, such as a pager that reads further. */
  footer?: ReactNode;
  /** Keeps the rows shown while a changed scope reads, for a scope that grows as it pages. */
  holdRows?: boolean;
  /** The insights panel default for everyone, for a list that can hold one. */
  insightsDefault?: InsightsDefaultControl | undefined;
  /** What keeps the viewer's insights picks, when `scopeKey` changes more often than the list does. */
  insightsScopeKey?: string | undefined;
  /** The panel's placement, when the page holds it above a remount of this one. */
  insightsPlacement?: InsightsPlacement | undefined;
}

/** What a page needs to change the team default display it opens over. */
export interface TeamDefaultControl {
  /** True while the team has a default of its own for this page. */
  isSet: boolean;
  /** Keeps a state's display options as the team default. */
  save: (state: ViewState) => Promise<unknown>;
  /** Drops the team default, back to the built-in display. */
  clear: () => Promise<unknown>;
}

/** Which save dialog is open: a new view, or the details of the one running. */
type Saving = 'new' | 'details' | null;

/** The page. */
export const IssueViewPage: React.FC<IssueViewPageProps> = ({
  workspaceId,
  slug,
  title,
  leading,
  tabs,
  scopeKey,
  scope,
  teams,
  base,
  view,
  composing = false,
  canEdit: permitted,
  homeTeam,
  emptyMessage,
  hideFilterFields,
  archive = false,
  titleAccessory,
  teamDefault,
  statusCategories,
  notice,
  focusGrouping = false,
  rank,
  saveScope,
  onRowsRead,
  rowNote,
  footer,
  holdRows = false,
  insightsDefault,
  insightsScopeKey,
  insightsPlacement,
}) => {
  const auth = useQueryAuth();
  const navigate = useNavigate();
  const { user } = useAuth();
  const { workspace } = useWorkspace();
  const offline = useOffline();
  const canEdit = permitted && !offline;
  const creator = useCreateIssue();
  const [params, setParams] = useSearchParams();
  const [saving, setSaving] = useState<Saving>(null);
  const [updating, setUpdating] = useState(false);
  const ownInsightsPlacement = useInsightsPlacement();
  const {
    open: insightsOpen,
    expanded: insightsExpanded,
    toggle: toggleInsights,
    toggleExpanded: toggleInsightsExpanded,
  } = insightsPlacement ?? ownInsightsPlacement;
  const [defaultBusy, setDefaultBusy] = useState(false);

  const state = useMemo(() => parseViewState(params, base), [params, base]);
  const setState = useCallback(
    (next: ViewState) => {
      setParams(writeViewState(next, base, params), { replace: true });
    },
    [setParams, base, params]
  );
  const changed = !sameViewState(state, base);
  const keepsFolds = view !== undefined || composing;
  const viewerFolds = useListFolds(
    workspaceId,
    keepsFolds ? undefined : scopeKey
  );
  const viewFoldSet = useMemo(
    () => new Set(state.collapsed),
    [state.collapsed]
  );
  const toggleViewFold = useCallback(
    (key: string) => {
      const next = new Set(state.collapsed);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      setState({ ...state, collapsed: [...next] });
    },
    [state, setState]
  );
  const setViewFolds = useCallback(
    (keys: readonly string[], folded: boolean) => {
      const next = new Set(state.collapsed);
      for (const key of keys) {
        if (folded) next.add(key);
        else next.delete(key);
      }
      setState({ ...state, collapsed: [...next] });
    },
    [state, setState]
  );
  const folds = keepsFolds
    ? {
        collapsed: viewFoldSet,
        onToggle: toggleViewFold,
        onSet: setViewFolds,
      }
    : {
        collapsed: viewerFolds.collapsed,
        onToggle: viewerFolds.toggle,
        onSet: viewerFolds.set,
      };
  const savedViewId = view?.view_id;
  const savedFolds = base.collapsed.length;
  useEffect(() => {
    if (savedViewId === undefined || workspaceId === '') return;
    const legacy = takeLegacyFolds(legacyFoldsKey(workspaceId, savedViewId));
    if (legacy.length === 0 || savedFolds > 0) return;
    setParams(
      (current) => {
        if (current.has('fold')) return current;
        const next = new URLSearchParams(current);
        for (const key of legacy) next.append('fold', key);
        return next;
      },
      { replace: true }
    );
  }, [savedViewId, workspaceId, savedFolds, setParams]);
  const displayChanged = !sameViewState(
    {
      ...state,
      filters: base.filters,
      match: base.match,
      groups: base.groups,
      q: base.q,
    },
    base
  );
  const runTeamDefault = useCallback(
    async (write: () => Promise<unknown>, done: string, failed: string) => {
      setDefaultBusy(true);
      try {
        await write();
        showToast(done);
      } catch (error) {
        showErrorToast(errorMessage(error, failed));
      } finally {
        setDefaultBusy(false);
      }
    },
    []
  );
  const teamDefaultActions =
    teamDefault === undefined
      ? undefined
      : {
          busy: defaultBusy,
          onSave: displayChanged
            ? () => {
                void runTeamDefault(
                  () => teamDefault.save(state),
                  'Saved as the team default.',
                  'Could not save the team default.'
                );
              }
            : undefined,
          onClear: teamDefault.isSet
            ? () => {
                void runTeamDefault(
                  teamDefault.clear,
                  'Team default cleared.',
                  'Could not clear the team default.'
                );
              }
            : undefined,
        };

  const teamIds = useMemo(() => teams.map((team) => team.id), [teams]);
  const configLists = useIssueContext(workspaceId, teamIds, user?.id);
  const query = withGroupTotals(viewStateQuery(state, scope), state);
  const queryJson = JSON.stringify(query);
  const onlyTeam = teamIds.length === 1 ? teamIds[0] : undefined;
  const teamStatuses =
    onlyTeam === undefined ? undefined : configLists.forTeam(onlyTeam).statuses;
  const wantsGroups =
    viewGroupsByStatus(state) &&
    teamStatuses !== undefined &&
    pagesByStatusGroup(query);
  const planStatuses = useGroupStatuses(
    workspaceId,
    wantsGroups ? onlyTeam : undefined,
    teamStatuses ?? NO_STATUSES
  );
  const lists = useStatusesFirst(
    configLists,
    wantsGroups && state.subGroupBy === 'none' ? onlyTeam : undefined,
    planStatuses
  );
  const statusGroups = useMemo(
    () =>
      wantsGroups && planStatuses.length > 0
        ? statusGroupPlan(
            JSON.parse(queryJson) as IssueListFilters,
            planStatuses
          )
        : null,
    [wantsGroups, planStatuses, queryJson]
  );
  const waitsForStatuses =
    wantsGroups && planStatuses.length === 0 && configLists.isLoading;
  const collection = useIssueCollection(
    workspaceId,
    scopeKey,
    query,
    workspaceId !== '' && teamIds.length > 0 && !waitsForStatuses,
    { holdRows, statusGroups }
  );
  const secondaryOpen = useFirstPageGate(!collection.isLoading);
  useEffect(() => {
    if (onRowsRead !== undefined && !collection.isLoading)
      onRowsRead(collection.issues);
  }, [onRowsRead, collection.isLoading, collection.issues]);
  const customersShown =
    workspace !== null &&
    workspace.role !== 'guest' &&
    isFeatureOn(workspace, 'customers');
  const releasesOn = isFeatureOn(workspace, 'releases');
  const { customers } = useCustomers(
    workspaceId,
    customersShown && secondaryOpen
  );
  const customerFields = useCustomerFields(
    workspaceId,
    customersShown && secondaryOpen
  );
  const customerRequests = useCustomerRequestMap(
    workspaceId,
    customersShown &&
      (state.groupBy === 'customer' ||
        state.subGroupBy === 'customer' ||
        showsCustomerProperties(state.visible))
  );
  const releaseIndex = useReleaseIndex(
    workspaceId,
    teamIds,
    releasesOn && teamIds.length > 0 && secondaryOpen
  );
  const namedTeams = useMemo(() => namedTeamIds(state), [state]);
  const filterContext = useMemo(
    () => ({
      ...lists.context,
      teams: teamFilterTeams(teams, namedTeams).map((team) => ({
        id: team.id,
        name: team.name,
        key: team.key_prefix,
        isMember: team.is_member === true,
      })),
      ...(customersShown
        ? {
            customers: customers.map((customer) => ({
              id: customer.customer_id,
              name: customer.name,
              revenue: customer.revenue,
              requestCount: customer.request_count,
            })),
            customerStatuses: customerFields.statuses,
            customerTiers: customerFields.tiers,
          }
        : {}),
      ...(releasesOn ? releaseContext(releaseIndex) : {}),
    }),
    [
      lists.context,
      teams,
      namedTeams,
      customersShown,
      customers,
      customerFields.statuses,
      customerFields.tiers,
      releasesOn,
      releaseIndex,
    ]
  );
  const viewLists = useMemo(
    () => ({ ...lists, context: filterContext }),
    [lists, filterContext]
  );
  const filterFields = useMemo(
    () =>
      hideFilterFields === undefined
        ? undefined
        : filterFieldsFor(filterContext).filter(
            (field) => !hideFilterFields.includes(field)
          ),
    [hideFilterFields, filterContext]
  );
  const panelFilters = useMemo(
    () => insightsFilters(state, scope),
    [state, scope]
  );
  const panelWidget = useMemo(
    () => widgetSourceFor(state, scope, view),
    [state, scope, view]
  );

  const scaleFor = useCallback(
    (teamId: string) =>
      teams.find((team) => team.id === teamId)?.estimate_scale ?? 'off',
    [teams]
  );
  const countsUnestimated = useCallback(
    (teamId: string) =>
      teams.find((team) => team.id === teamId)?.estimate_count_unestimated ===
      true,
    [teams]
  );
  const listEstimates = teams.some((team) => team.estimate_scale !== 'off');
  const estimateOptionsFor = useCallback(
    (teamId: string) =>
      estimateOptionsOf(teams.find((team) => team.id === teamId)),
    [teams]
  );
  const teamNameFor = useCallback(
    (teamId: string) => teams.find((team) => team.id === teamId)?.name,
    [teams]
  );
  const workspaceRole = workspace?.role;
  const canEditIssue = useCallback(
    (issue: { team_id: string }) => {
      const team = teams.find((item) => item.id === issue.team_id);
      return (
        !offline &&
        (team === undefined ||
          (!isRetired(team) && canWriteIssues(workspaceRole, team.role)))
      );
    },
    [teams, workspaceRole, offline]
  );

  const menuTeamId = homeTeam?.id ?? '';
  const { data: teamViews } = usePolledQuery(
    (context) =>
      listViews(workspaceId, { scope: 'all', team_id: menuTeamId }, context),
    {
      parse: ViewReadArraySchema,
      intervalMs: LOOKUP_POLL_MS,
      enabled:
        workspaceId !== '' &&
        menuTeamId !== '' &&
        view === undefined &&
        secondaryOpen,
      queryKey: viewsKey(workspaceId, 'all', menuTeamId),
      auth,
    }
  );

  const openSaveNew = (): void => {
    if (usesFocusGrouping(state)) {
      showErrorToast(FOCUS_SAVE_REFUSED);
      return;
    }
    setSaving('new');
  };

  const saveNew = async (details: ViewDetails): Promise<void> => {
    if (usesFocusGrouping(state)) {
      showErrorToast(FOCUS_SAVE_REFUSED);
      return;
    }
    const teamId = details.teamId;
    const savedOver = saveScope ?? scope;
    const runsOver =
      teamId === undefined || typeof savedOver.team_id === 'string'
        ? savedOver
        : { ...savedOver, team_id: teamId };
    try {
      const created = await createView(workspaceId, {
        ...stateToViewBody(
          keepsFolds
            ? state
            : { ...state, collapsed: [...viewerFolds.collapsed] },
          details.name,
          runsOver,
          details.shared ? teamId : undefined,
          { shared: details.shared, look: details.look }
        ),
        ...(insightsDefault?.display === null ||
        insightsDefault?.display === undefined
          ? {}
          : { insights_display: insightsDefault.display }),
      });
      refreshViewLists(workspaceId, teamId);
      setSaving(null);
      showToast(`Saved view ${created.name}.`);
      void navigate(viewPath(slug, created.view_id));
    } catch (error) {
      showErrorToast(errorMessage(error, 'Could not save the view.'));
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
    } catch (error) {
      showErrorToast(errorMessage(error, 'Could not update the view.'));
    }
  };

  const saveOver = async (): Promise<void> => {
    if (view === undefined) return;
    setUpdating(true);
    try {
      await updateView(workspaceId, view.view_id, {
        filter: stateToViewFilter(state, scope),
        ...stateToViewDisplay(state),
      });
      invalidateQueries(viewKey(workspaceId, view.view_id));
      refreshViewLists(workspaceId, view.team_id ?? undefined);
      showToast('View updated.');
    } catch (error) {
      showErrorToast(errorMessage(error, 'Could not update the view.'));
    } finally {
      setUpdating(false);
    }
  };

  const reset = (): void => {
    setParams(writeViewState(base, base, params), { replace: true });
  };

  const discard = (): void => {
    if (composing) {
      void navigate(viewsPath(slug));
      return;
    }
    reset();
  };

  useShortcut({
    keys: INSIGHTS_PANEL_KEYS,
    label: 'Toggle view insights',
    scope: 'page',
    group: 'View',
    handler: (event) => {
      event?.preventDefault();
      toggleInsights();
    },
  });
  useShortcut({
    keys: SAVE_VIEW_KEYS,
    label: 'Save as view',
    scope: 'page',
    group: 'View',
    enabled: !archive && saving === null,
    handler: openSaveNew,
  });
  useShortcut({
    keys: 'mod+s',
    label: 'Save view changes',
    scope: 'page',
    group: 'View',
    enabled: view !== undefined && changed && !updating && saving === null,
    handler: (event) => {
      event?.preventDefault();
      void saveOver();
    },
  });

  const viewControls =
    archive || view !== undefined || composing ? null : (
      <Button
        size="sm"
        variant="ghost"
        className="gap-1.5"
        title={saveViewTitle()}
        onClick={openSaveNew}
      >
        <LuBookmarkPlus aria-hidden="true" className="h-3.5 w-3.5" />
        Save as view
      </Button>
    );

  const saveBar =
    archive || !(composing || (view !== undefined && changed)) ? null : (
      <div
        role="region"
        aria-label="Unsaved view changes"
        className="flex w-full flex-wrap items-center gap-2 rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs"
      >
        <span
          aria-hidden="true"
          className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent"
        />
        <span className="text-text-muted">
          {composing ? 'New view, not saved yet' : 'Unsaved changes'}
        </span>
        <span className="flex-1" />
        <Button size="sm" variant="ghost" onClick={discard}>
          Discard
        </Button>
        {view !== undefined && (
          <Button size="sm" variant="ghost" onClick={openSaveNew}>
            Save as new
          </Button>
        )}
        <Button
          size="sm"
          variant="primary"
          disabled={updating}
          onClick={() => {
            if (view === undefined) openSaveNew();
            else void saveOver();
          }}
        >
          Save
        </Button>
      </div>
    );

  const viewsMenu =
    !archive && view === undefined && (teamViews ?? []).length > 0 ? (
      <Menu
        label="Views"
        align="end"
        trigger={(props) => (
          <Button {...props} size="sm" variant="ghost" className="gap-1.5">
            <LuLayers aria-hidden="true" className="h-3.5 w-3.5" />
            Views
          </Button>
        )}
      >
        <MenuLabel>Saved views</MenuLabel>
        {(teamViews ?? []).map((item) => (
          <MenuItem key={item.view_id} to={viewPath(slug, item.view_id)}>
            {item.name}
          </MenuItem>
        ))}
      </Menu>
    ) : null;

  const toolbar = (
    <div className="flex w-full min-w-0 flex-col gap-2">
      <div
        data-toolbar-row=""
        className={cn(
          'phone-scroll-row flex w-full flex-wrap items-center gap-2',
          tabs !== undefined && homeTeam !== undefined && 'sm:flex-nowrap',
          TOOLBAR_ROW_HEIGHT
        )}
      >
        {tabs}
        <FilterButton
          filters={state.filters}
          match={state.match}
          groups={state.groups}
          context={filterContext}
          {...(filterFields === undefined ? {} : { fields: filterFields })}
          onChange={(filters) => {
            setState({ ...state, filters });
          }}
          onLogicChange={(logic) => {
            setState({ ...state, ...logic });
          }}
        />
        <span className="flex-1" />
        {viewControls}
        {viewsMenu}
        <IconButton
          size="sm"
          label={`${insightsOpen ? 'Close' : 'Open'} view insights (${displayKeys(INSIGHTS_PANEL_KEYS)[0] ?? ''})`}
          aria-pressed={insightsOpen}
          className={insightsOpen ? 'bg-raised text-text' : ''}
          onClick={toggleInsights}
        >
          <LuChartBar aria-hidden="true" className="h-3.5 w-3.5" />
        </IconButton>
        <DisplayMenu
          state={state}
          onChange={setState}
          archive={archive}
          groupFields={groupFieldsFor(filterContext, { focus: focusGrouping })}
          context={filterContext}
          teamDefault={teamDefaultActions}
          customerSorts={customersShown}
          estimates={listEstimates}
          onReset={
            !displayChanged && (keepsFolds || viewerFolds.collapsed.size === 0)
              ? undefined
              : () => {
                  if (!keepsFolds) viewerFolds.clear();
                  setState({
                    ...base,
                    filters: state.filters,
                    match: state.match,
                    groups: state.groups,
                    q: state.q,
                  });
                }
          }
        />
      </div>
      <FilterChips
        filters={state.filters}
        match={state.match}
        groups={state.groups}
        context={filterContext}
        {...(filterFields === undefined ? {} : { fields: filterFields })}
        onChange={(filters) => {
          setState({ ...state, filters });
        }}
        onLogicChange={(logic) => {
          setState({ ...state, ...logic });
        }}
      />
      {saveBar}
    </div>
  );

  const scopedTeamId = scope.team_id;
  const share =
    !canEdit || archive ? null : view !== undefined ? (
      view.team_id ? (
        <ShareButton
          workspaceId={workspaceId}
          targetType="view"
          targetId={view.view_id}
        />
      ) : null
    ) : typeof scopedTeamId === 'string' && scopedTeamId !== '' ? (
      <ShareButton
        workspaceId={workspaceId}
        targetType="filter"
        targetId={scopedTeamId}
        snapshot={{
          filter: stateToViewFilter(state, scope),
          sort: state.ordering,
        }}
      />
    ) : null;

  const newIssue =
    canEdit && !archive && creator.canCreate ? (
      <Button
        size="sm"
        variant="primary"
        className="gap-1.5"
        onClick={() => {
          creator.open({
            ...(homeTeam === undefined ? {} : { teamId: homeTeam.id }),
            onCreated: () => {
              invalidateQueries(collection.queryKey);
            },
          });
        }}
      >
        <LuPlus aria-hidden="true" className="h-3.5 w-3.5" />
        <span className="max-sm:sr-only">New issue</span>
      </Button>
    ) : null;

  const exportCsv = (
    <ExportCsvButton
      workspaceId={workspaceId}
      filters={viewStateQuery(state, scope)}
      name={view?.name ?? homeTeam?.name ?? scopeKey}
    />
  );

  const viewActions =
    view === undefined ? null : (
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
        <ViewHeaderMenu workspaceId={workspaceId} slug={slug} view={view} />
      </>
    );

  const actions = (
    <div className="flex items-center gap-1.5">
      {viewActions}
      {exportCsv}
      {share}
      {newIssue}
    </div>
  );

  return (
    <WorkspaceShell
      title={title}
      titleAccessory={
        view === undefined ? (
          titleAccessory
        ) : (
          <FavoriteButton
            workspaceId={workspaceId}
            kind="view"
            targetId={view.view_id}
            title={view.name}
          />
        )
      }
      leading={leading}
      actions={actions}
      toolbar={toolbar}
      flush
    >
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div
          className={`min-h-0 min-w-0 flex-1 flex-col ${insightsOpen && insightsExpanded ? 'hidden' : 'flex'}`}
        >
          {notice !== undefined && <div className="px-4 pt-3">{notice}</div>}
          <IssueListView
            slug={slug}
            state={state}
            onStateChange={setState}
            collection={collection}
            lists={viewLists}
            scaleFor={scaleFor}
            countsUnestimated={countsUnestimated}
            estimateOptionsFor={estimateOptionsFor}
            {...(teams.length > 1 ? { teamNameFor } : {})}
            canEdit={canEdit}
            {...(teams.length > 1 ? { canEditIssue } : {})}
            createTeamId={homeTeam?.id}
            folds={folds}
            {...(emptyMessage === undefined ? {} : { emptyMessage })}
            filterFields={filterFields}
            statusCategories={statusCategories}
            {...(customersShown ? { customerRequests } : {})}
            rank={rank}
            rowNote={rowNote}
            footer={footer}
          />
        </div>
        {insightsOpen && (
          <InsightsPanel
            key={insightsScopeKey ?? scopeKey}
            workspaceId={workspaceId}
            scopeKey={insightsScopeKey ?? scopeKey}
            filters={panelFilters}
            widget={panelWidget}
            sharedDefault={insightsDefault}
            onPick={(field, value) => {
              setState({
                ...state,
                filters: narrowTo(state.filters, field, value),
              });
            }}
            expanded={insightsExpanded}
            onToggleExpanded={toggleInsightsExpanded}
            onClose={toggleInsights}
            className={
              insightsExpanded
                ? 'min-w-0 flex-1'
                : 'max-h-[45%] border-t border-line lg:max-h-none lg:w-96 lg:shrink-0 lg:border-t-0 lg:border-l xl:w-[28rem]'
            }
          />
        )}
      </div>
      {saving === 'new' && (
        <SaveViewDialog
          open
          onClose={() => {
            setSaving(null);
          }}
          title={view === undefined ? 'Save view' : 'Save as new view'}
          teams={teams}
          initialTeamId={homeTeam?.id}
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
    </WorkspaceShell>
  );
};

export default IssueViewPage;
