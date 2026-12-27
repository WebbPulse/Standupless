/**
 * An issue list or board, worked from the keyboard the way an issue tracker
 * is worked in practice: j and k move, x selects, Shift extends, Enter opens,
 * Space peeks, s, p, a, l, Shift+E, Shift+M, Shift+C, Shift+P and Shift+D change a
 * property on the selection or the focused issue, Cmd or Ctrl+Shift+P sets
 * or removes their parent issue, Cmd or Ctrl+Shift+M moves them to another
 * team, r or e renames the focused issue, i assigns them to the
 * viewer or back off them, the palette and the row menu duplicate one issue
 * or convert it into a project, M then B, X, R or M marks one issue as
 * blocked by, blocking, related to or a duplicate of another, Cmd or
 * Ctrl+Shift+. copies one issue's git branch name, # archives or restores
 * them, Cmd or Ctrl+Shift+C and D add them to the active cycle and clear
 * their due date, Shift+L clears their labels without a picker, Shift+0, 1, 2
 * or 4 set their priority, and Cmd or
 * Ctrl+Delete deletes them after a confirmation. On a
 * board j and k stay in the focused column and the side arrows cross to the next column
 * holding a card, and t folds the focused card's swimlane, moving the focus off
 * the hidden card so no key acts on it, and a second t unfolds the lane and
 * brings the focus back. In a list that nests
 * sub-issues, the right arrow unfolds a parent or steps into its first
 * sub-issue and the left arrow folds it or steps back out to the parent. A right
 * click on a row or a card opens the same commands as a menu, and the bulk
 * bar under a selection, on a list or a board, offers them as buttons and a
 * More menu, subscribing and unsubscribing included. Opening an
 * issue remembers the view's order, so the issue page can step through it.
 * In a manually ordered view, Alt+Up and Alt+Down move the selection, or the
 * focused issue with nothing selected, a place within its group, or its board
 * column, and save the order a drag would. Shift+X or Shift+click selects the
 * range from the anchor, and the Shift arrows grow and shrink a range around
 * where it started, leaving alone what was selected before it. A tap of Space
 * toggles the peek, and holding it keeps the peek open only until release.
 * The keys go through the workspace
 * shortcut registry, so they stand down in text fields and dialogs, show in
 * the help overlay, and the property ones are offered as actions in the
 * command palette. On a touch screen a list row swipes right to its status
 * picker and left to a quick menu, and pulling the list down from its top
 * refetches it.
 */

import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import type React from 'react';
import {
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { invalidateQueries } from '@webbpulse/api-client/react';
import { useLocation, useNavigate } from 'react-router-dom';
import type { OrderedIssueRead } from '../../../api/issues';
import { NONE } from '../../../api/issues';
import {
  createCustomerRequest,
  deleteCustomerRequest,
} from '../../../api/customers';
import {
  useCreateIssue,
  type CreateIssueOptions,
} from '../../../hooks/useCreateIssue';
import type { CustomerRequestMap } from '../../../hooks/useCustomerRequestMap';
import { useBranchNaming } from '../../../hooks/useBranchNaming';
import type { IssueCollection } from '../../../hooks/useIssueCollection';
import { useMilestoneContext } from '../../../hooks/useMilestoneContext';
import { useStoredSet } from '../../../hooks/useStoredSet';
import { useCoarsePointer } from '../../../hooks/useCoarsePointer';
import { useLatestCallback } from '../../../hooks/useLatestCallback';
import { useSharedValue } from '../../../hooks/useSharedValue';
import { usePullToRefresh } from '../../../hooks/usePullToRefresh';
import {
  subjectOf,
  usePublishIssueSubject,
} from '../../../hooks/useIssueSubject';
import type { IssueContextState } from '../../../hooks/useIssueContext';
import { useProjectsById, withProjects } from '../../../hooks/useProjectLookup';
import { usePeekIssue } from '../../../hooks/usePeekIssue';
import { useQuickActions } from '../../../hooks/useQuickActions';
import { useShortcut } from '../../../hooks/useShortcuts';
import { WorkspaceContext } from '../../../contexts/WorkspaceContextDefinition';
import { desktopOpenInNewTab } from '../../../lib/desktop';
import { errorMessage } from '../../../lib/errors';
import {
  filterFieldsFor,
  filterValuesFor,
  groupIssues,
  hiddenColumnKey,
  splitHiddenSections,
  manualEdgeKeys,
  type ManualPlacement,
  manualStepKeys,
  narrowFilters,
  parentsIn,
  shownIssues,
  showsCustomerProperties,
  type CustomerMove,
  sortIssues,
  statusGroupKey,
  type FilterField,
  type IssueGroup,
  type ViewState,
  withinStatusCategories,
  withLayout,
} from '../../../lib/issueView';
import {
  COPY_BRANCH_KEYS,
  COPY_ISSUE_ID_KEYS,
  COPY_ISSUE_MARKDOWN_LABEL,
  COPY_ISSUE_URL_KEYS,
  copyBranchName,
  copyIssueMarkdown,
  copyText,
  issueUrl,
  type BranchStart,
} from '../../../lib/copyIssue';
import { allArchived } from '../../../lib/issueDisplay';
import { setSubscriptions } from '../../../lib/bulkIssueActions';
import { boardStep } from '../../../lib/boardNav';
import {
  CONVERT_TO_PROJECT_LABEL,
  DUPLICATE_AS_DRAFT_LABEL,
  DUPLICATE_ISSUE_LABEL,
  duplicateAsks,
  convertedPath,
  duplicatePath,
  openDuplicateDraft,
  runDuplicate,
} from '../../../lib/issueConversion';
import { rememberTrail } from '../../../lib/issueTrail';
import { showToast } from '../../../lib/toast';
import { foldedParentKey, parentRefOf, treeRows } from '../../../lib/issueTree';
import { rememberOpenedIssue } from '../../../lib/openedIssues';
import { issuePath } from '../../../lib/paths';
import {
  customersKey,
  targetCustomerRequestsKey,
  workspaceCustomerRequestsKey,
} from '../../../lib/queryKeys';
import type { EstimateOptions } from '../../../lib/validation';
import type {
  EstimateScale,
  LinkType,
  StatusCategory,
} from '../../../types/Api';
import {
  LuBell,
  LuBellOff,
  LuCalendar,
  LuCopy,
  LuCornerUpLeft,
  LuHexagon,
  LuLink2,
  LuRefreshCw,
  LuUsers,
} from 'react-icons/lu';
import { ErrorAlert } from '../../ui/alert';
import { Button } from '../../ui/button';
import EmptyState, { EmptyStateButton } from '../../ui/empty-state';
import { cn } from '@webbpulse/ui';
import { SkeletonRows } from '../../ui/skeleton';
import LoadError from '../../ui/load-error';
import { useDelayedPending } from '../../../hooks/useDelayedPending';
import ConfirmDeleteIssuesDialog from '../ConfirmDeleteIssuesDialog';
import ConfirmRemoveCustomerRequestDialog from '../ConfirmRemoveCustomerRequestDialog';
import BoardLayout from './BoardLayout';
import BulkBar, { type BulkBarMenuItem } from './BulkBar';
import {
  createRowFocusStore,
  IssueViewEnvContext,
  RowFocusContext,
  type IssueViewEnv,
  type RowFocusStore,
} from './IssueViewContext';
import IssueRowMenu from './IssueRowMenu';
import IssueQuickMenu from './IssueQuickMenu';
import PullIndicator from '../../ui/PullIndicator';
import GroupLoadFoot from './GroupLoadFoot';
import ListRows, { type IssueSection } from './ListRows';
import PropertyCommand from './PropertyCommand';
import StatusPositionKeys from './StatusPositionKeys';
import { usePropertyValues } from './propertyValues';
import AddRelationDialog from '../AddRelationDialog';
import ConvertToProjectDialog from '../ConvertToProjectDialog';
import DuplicateIssueDialog from '../DuplicateIssueDialog';
import {
  MOVE_ISSUE_KEYS,
  MOVE_ISSUE_LABEL,
  SelectionMoveDialog,
} from '../MoveIssueDialog';
import RenameIssueDialog from '../RenameIssueDialog';
import { RELATION_COMMANDS } from '../RelationGlyphs';
import SetParentDialog, { SET_PARENT_KEYS } from '../SetParentDialog';
import {
  ARCHIVE_ISSUE_KEYS,
  TOGGLE_SWIMLANE_KEYS,
  DELETE_ISSUE_KEYS,
  EDIT_ISSUE_KEYS,
  EDIT_ISSUE_LABEL,
  RENAME_ISSUE_KEYS,
  PROPERTY_KEYS,
  type CommandProperty,
} from './propertyKeys';

/** Props for IssueListView. */
export interface IssueListViewProps {
  slug: string;
  state: ViewState;
  onStateChange: (state: ViewState) => void;
  collection: IssueCollection;
  lists: IssueContextState;
  scaleFor: (teamId: string) => EstimateScale;
  /** Whether a team counts an unestimated issue as one point in a total estimate. */
  countsUnestimated?: ((teamId: string) => boolean) | undefined;
  estimateOptionsFor?: (teamId: string) => EstimateOptions;
  teamNameFor?: (teamId: string) => string | undefined;
  canEdit: boolean;
  /**
   * Whether the viewer may edit one issue, for a view spanning teams where
   * they write to some and not others. Left out, every issue follows `canEdit`.
   */
  canEditIssue?: ((issue: OrderedIssueRead) => boolean) | undefined;
  /** The team a group's create button files into, when the view has one team. */
  createTeamId?: string | undefined;
  /** The project new issues are filed into, when the view is one project's. */
  createProjectId?: string | undefined;
  /** The cycle new issues are filed into, when the view is one cycle's. */
  createCycleId?: string | undefined;
  /** What an empty list says. */
  emptyMessage?: string;
  /**
   * The folded groups, swimlanes and hidden board columns, held by the page:
   * a saved view keeps them with its display and any other list keeps them
   * for the viewer. Left out, they last only while the view is open.
   */
  folds?: ListFoldControl | undefined;
  /**
   * The fields a chip click may filter on. Left out, every field the view's
   * filter menu offers.
   */
  filterFields?: readonly FilterField[] | undefined;
  /**
   * The status categories the view's scope covers. Status groups and board
   * columns outside them are left out. Left out, every category shows.
   */
  statusCategories?: readonly StatusCategory[] | undefined;
  /**
   * Which customers requested each issue, read by the page while the view
   * groups by customer or shows a customer property. Left out, customer
   * groups hold no issue and rows show no customers.
   */
  customerRequests?: CustomerRequestMap | undefined;
  /** Positions by issue id the manual ordering follows, as {@link SortOptions} reads them. */
  rank?: ReadonlyMap<string, number> | undefined;
  /** Muted text after each list row's title, as {@link IssueViewEnv} reads it. */
  rowNote?: ((issue: OrderedIssueRead) => React.ReactNode) | undefined;
  /** What the list shows below its last row, such as a pager that reads further. */
  footer?: React.ReactNode | undefined;
}

/**
 * The folds a page holds for its list, the toggle for one of them, and a
 * setter that folds or unfolds many at once.
 */
export interface ListFoldControl {
  collapsed: ReadonlySet<string>;
  onToggle: (key: string) => void;
  /**
   * Folds or unfolds every key named in one write. Left out, each key that
   * differs is toggled in turn, which suits a toggle that reads its latest set.
   */
  onSet?: ((keys: readonly string[], folded: boolean) => void) | undefined;
}

/** How long Space must be down for its release to close the peek it opened. */
const PEEK_HOLD_MS = 300;

/** The palette label of each property command. */
const PROPERTIES: { property: CommandProperty; label: string }[] = [
  { property: 'status', label: 'Change status' },
  { property: 'priority', label: 'Change priority' },
  { property: 'assignee', label: 'Assign' },
  { property: 'labels', label: 'Change labels' },
  { property: 'estimate', label: 'Set estimate' },
  { property: 'milestone', label: 'Set milestone' },
  { property: 'cycle', label: 'Move to cycle' },
  { property: 'project', label: 'Move to project' },
  { property: 'dueDate', label: 'Set due date' },
];

/** A property command open on a set of issues, named by id. */
interface OpenCommand {
  property: CommandProperty;
  ids: string[];
}

/** The row menu open at the pointer, on a set of issues named by id. */
interface OpenMenu {
  x: number;
  y: number;
  ids: string[];
}

/** The relation dialog open on one issue, starting on a relation. */
interface OpenRelation {
  id: string;
  type: LinkType;
}

/** Where an issue sits in the list's sub-issue tree. */
interface TreeNode {
  parentId: string | null;
  childCount: number;
}

/** Binds one property key to opening its command, while it can act. */
const PropertyShortcut: React.FC<{
  keys: string;
  label: string;
  enabled: boolean;
  onRun: () => void;
}> = ({ keys, label, enabled, onRun }) => {
  useShortcut({ keys, label, scope: 'issue', enabled, handler: onRun });
  return null;
};

/** The view. */
/**
 * The loaded issues some loaded issue names as its parent, cut down to what a
 * child row shows of its parent and sorted by id. Shared across polls, it
 * keeps the parent lookup steady unless a parent row itself changed, so an
 * edit to any other issue leaves every row's environment as it was.
 */
const parentRowsIn = (issues: readonly OrderedIssueRead[]) => {
  const named = new Set<string>();
  for (const issue of issues) {
    if (issue.parent_id !== null) named.add(issue.parent_id);
  }
  return issues
    .filter((issue) => named.has(issue.id))
    .map((issue) => ({
      id: issue.id,
      key: issue.key,
      title: issue.title,
      progress: issue.progress,
    }))
    .sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
};

/**
 * Hands rows the view environment and the focus store together, so focus
 * moves reach rows through the store without changing the environment every
 * row and cell reads.
 */
const IssueViewProviders: React.FC<{
  env: IssueViewEnv;
  focus: RowFocusStore;
  children: React.ReactNode;
}> = ({ env, focus, children }) => (
  <IssueViewEnvContext.Provider value={env}>
    <RowFocusContext.Provider value={focus}>
      {children}
    </RowFocusContext.Provider>
  </IssueViewEnvContext.Provider>
);

export const IssueListView: React.FC<IssueListViewProps> = ({
  slug,
  state,
  onStateChange,
  collection,
  lists,
  scaleFor,
  countsUnestimated,
  estimateOptionsFor,
  teamNameFor,
  canEdit,
  canEditIssue,
  createTeamId,
  createProjectId,
  createCycleId,
  emptyMessage = 'No issues match this view.',
  folds,
  filterFields,
  statusCategories,
  customerRequests,
  rank,
  rowNote,
  footer,
}) => {
  const navigate = useNavigate();
  const location = useLocation();
  const workspace = useContext(WorkspaceContext)?.workspace;
  const workspaceId = workspace?.id ?? '';
  const { peekIssue, peekedKey, closePeek } = usePeekIssue();
  const creator = useCreateIssue();
  const { forTeam, createLabel } = lists;
  const listContext = useSharedValue(lists.context);
  const { queryKey } = collection;
  const update = useLatestCallback(collection.update);
  const loaded = useSharedValue(collection.issues);
  const byParent = state.groupBy === 'parent' || state.subGroupBy === 'parent';
  const byCustomer =
    customerRequests !== undefined &&
    listContext.customers !== undefined &&
    (state.groupBy === 'customer' ||
      state.subGroupBy === 'customer' ||
      showsCustomerProperties(state.visible));
  const parents = useMemo(
    () => (byParent ? parentsIn(loaded) : undefined),
    [byParent, loaded]
  );
  const rowProjectIds = useMemo(
    () => loaded.map((issue) => issue.project_id),
    [loaded]
  );
  const rowProjects = useProjectsById(
    workspaceId,
    rowProjectIds,
    listContext.projects
  );
  const context = useMemo(
    () => ({
      ...listContext,
      projects: withProjects(listContext.projects, rowProjects),
      ...(parents === undefined ? {} : { parents }),
      ...(byCustomer && customerRequests !== undefined
        ? { customerRequests: customerRequests.byIssue }
        : {}),
    }),
    [parents, byCustomer, listContext, rowProjects, customerRequests?.byIssue]
  );

  const [ownFolds, toggleOwnFold] = useStoredSet(undefined);
  const collapsed = folds?.collapsed ?? ownFolds;
  const onToggle = folds?.onToggle ?? toggleOwnFold;
  const onFoldMany = folds?.onSet;
  const [focusedId, setFocusedId] = useState<string | null>(null);
  const [foldedLane, setFoldedLane] = useState<{
    key: string;
    issueId: string;
  } | null>(null);
  const [selected, setSelected] = useState<ReadonlySet<string>>(
    () => new Set()
  );
  const [anchor, setAnchor] = useState<string | null>(null);
  const [command, setCommand] = useState<OpenCommand | null>(null);
  const [parenting, setParenting] = useState<string[] | null>(null);
  const [converting, setConverting] = useState<string | null>(null);
  const [duplicating, setDuplicating] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [relating, setRelating] = useState<OpenRelation | null>(null);
  const [menu, setMenu] = useState<OpenMenu | null>(null);
  const [quick, setQuick] = useState<{
    id: string;
    x: number;
    y: number;
  } | null>(null);
  const [deleting, setDeleting] = useState<OrderedIssueRead[] | null>(null);
  const [withdrawing, setWithdrawing] = useState<{
    issue: OrderedIssueRead;
    customerId: string;
  } | null>(null);
  const [moving, setMoving] = useState<string[] | null>(null);
  const scrollOnFocus = useRef(false);
  const rangeLive = useRef(false);
  const rangeAdded = useRef<ReadonlySet<string>>(new Set());
  const peekHold = useRef<number | null>(null);

  const { showSubIssues, completed } = state;
  const sorted = useMemo(
    () =>
      sortIssues(
        shownIssues(loaded, { showSubIssues, completed }, context),
        state.ordering,
        {
          reverse: state.reverse,
          context,
          rank,
          completedByRecency: state.completedByRecency,
        }
      ),
    [
      loaded,
      state.ordering,
      state.reverse,
      state.completedByRecency,
      showSubIssues,
      completed,
      context,
      rank,
    ]
  );
  const byId = useMemo(
    () => new Map(sorted.map((issue) => [issue.id, issue])),
    [sorted]
  );
  const parentRows = useSharedValue(
    useMemo(() => parentRowsIn(loaded), [loaded])
  );
  const parentIndex = useMemo(
    () => new Map(parentRows.map((row) => [row.id, row])),
    [parentRows]
  );
  const parentOf = useCallback(
    (issue: OrderedIssueRead) => parentRefOf(issue, parentIndex),
    [parentIndex]
  );

  const groupLoads = collection.groups;
  const groupLoad = useMemo(() => {
    if (groupLoads === undefined) return undefined;
    const byKey = new Map<string, StatusGroupLoad>();
    for (const status of context.statuses) {
      const load = groupLoads.get(status.id);
      if (load !== undefined) byKey.set(statusGroupKey(status), load);
    }
    return (key: string): StatusGroupLoad | undefined => byKey.get(key);
  }, [groupLoads, context.statuses]);
  const groupsUnread =
    groupLoads !== undefined &&
    [...groupLoads.values()].some(
      (load) => load.hasMore || (load.total ?? 0) > 0
    );
  const listLoad = collection.more;
  const pagedAhead =
    (collection.sortedWithinLoaded === true &&
      groupLoads !== undefined &&
      [...groupLoads.values()].some(
        (load) => load.requested && load.hasMore
      )) ||
    (listLoad?.hasMore === true &&
      (state.groupBy !== 'none' || state.layout === 'board'));

  const sections = useMemo<IssueSection[]>(() => {
    const field =
      state.layout === 'board' && state.groupBy === 'none'
        ? 'status'
        : state.groupBy;
    const paged = field === 'status' ? groupLoad : undefined;
    const holds = (group: IssueGroup): boolean => {
      if (state.showEmpty || group.issues.length > 0) return true;
      const load = paged?.(group.key);
      return load !== undefined && (load.hasMore || (load.total ?? 0) > 0);
    };
    return withinStatusCategories(
      groupIssues(sorted, field, context, true).filter(holds),
      field,
      statusCategories
    ).map((group) => ({
      group,
      subs:
        state.subGroupBy === 'none' || field === 'none'
          ? null
          : groupIssues(group.issues, state.subGroupBy, context, false),
    }));
  }, [
    sorted,
    context,
    statusCategories,
    state.groupBy,
    state.subGroupBy,
    state.showEmpty,
    state.layout,
    groupLoad,
  ]);

  const swimlanes = useMemo(
    () =>
      state.layout === 'board' && state.subGroupBy !== 'none'
        ? groupIssues(sorted, state.subGroupBy, context, false)
        : null,
    [sorted, context, state.layout, state.subGroupBy]
  );

  const board = useMemo<string[][][] | null>(() => {
    if (state.layout !== 'board') return null;
    const seen = new Set<string>();
    const take = (issues: OrderedIssueRead[]): string[] =>
      issues.flatMap((issue) => {
        if (seen.has(issue.id)) return [];
        seen.add(issue.id);
        return [issue.id];
      });
    if (swimlanes !== null) {
      const field = state.groupBy === 'none' ? 'status' : state.groupBy;
      return swimlanes
        .filter((lane) => !collapsed.has(`lane/${lane.key}`))
        .map((lane) =>
          groupIssues(lane.issues, field, context, false)
            .filter((column) => !collapsed.has(hiddenColumnKey(column.key)))
            .map((column) => take(column.issues))
        );
    }
    return [
      sections
        .filter(({ group }) => !collapsed.has(hiddenColumnKey(group.key)))
        .map(({ group }) => take(group.issues)),
    ];
  }, [sections, swimlanes, context, collapsed, state.layout, state.groupBy]);

  const listSections = useMemo(
    () => splitHiddenSections(sections, collapsed).shown,
    [sections, collapsed]
  );

  const nest = state.layout === 'list' && showSubIssues;
  const { order, tree } = useMemo(() => {
    const nodes = new Map<string, TreeNode>();
    if (board !== null) return { order: board.flat(2), tree: nodes };
    const seen = new Set<string>();
    const ids: string[] = [];
    const take = (issues: OrderedIssueRead[]): void => {
      const rows = treeRows(issues, nest, (id) =>
        collapsed.has(foldedParentKey(id))
      );
      for (const row of rows) {
        const id = row.issue.id;
        if (seen.has(id)) continue;
        seen.add(id);
        ids.push(id);
        nodes.set(id, { parentId: row.parentId, childCount: row.childCount });
      }
    };
    for (const { group, subs } of listSections) {
      if (collapsed.has(group.key)) continue;
      if (subs === null) {
        take(group.issues);
        continue;
      }
      for (const sub of subs) {
        if (!collapsed.has(`${group.key}/${sub.key}`)) take(sub.issues);
      }
    }
    return { order: ids, tree: nodes };
  }, [board, listSections, collapsed, nest]);

  const from = `${location.pathname}${location.search}`;
  const rememberOrder = useLatestCallback(() => {
    rememberTrail({
      slug,
      keys: order.flatMap((id) => {
        const issue = byId.get(id);
        return issue === undefined ? [] : [issue.key];
      }),
      from,
    });
  });
  const openIssue = (issue: OrderedIssueRead): void => {
    rememberOrder();
    rememberOpenedIssue(workspaceId, issue);
    void navigate(issuePath(slug, issue.key));
  };

  const focused = focusedId !== null && byId.has(focusedId) ? focusedId : null;
  const [focusStore] = useState(() => createRowFocusStore(focused, peekedKey));
  useLayoutEffect(() => {
    focusStore.publish(focused, peekedKey);
  }, [focusStore, focused, peekedKey]);
  const liveSelected = useMemo(
    () =>
      [...selected].every((id) => byId.has(id))
        ? selected
        : new Set([...selected].filter((id) => byId.has(id))),
    [selected, byId]
  );
  const targets = useMemo(() => {
    if (liveSelected.size > 0) {
      const shown = new Set(order);
      return [
        ...order.flatMap((id) => (liveSelected.has(id) ? [byId.get(id)] : [])),
        ...sorted.filter(
          (issue) => liveSelected.has(issue.id) && !shown.has(issue.id)
        ),
      ].filter((issue): issue is OrderedIssueRead => issue !== undefined);
    }
    const issue = focused === null ? undefined : byId.get(focused);
    return issue === undefined ? [] : [issue];
  }, [liveSelected, focused, order, byId, sorted]);

  useEffect(() => {
    if (!scrollOnFocus.current || focused === null) return;
    scrollOnFocus.current = false;
    const row = document.querySelector<HTMLElement>(
      `[data-row-id="${CSS.escape(focused)}"]`
    );
    if (typeof row?.scrollIntoView === 'function')
      row.scrollIntoView({ block: 'nearest' });
  }, [focused]);

  const lastPeeked = useRef<string | null>(peekedKey);
  useEffect(() => {
    if (lastPeeked.current !== null && lastPeeked.current !== peekedKey) {
      invalidateQueries(queryKey);
    }
    lastPeeked.current = peekedKey;
  }, [peekedKey, queryKey]);

  const peek = useCallback(
    (issue: OrderedIssueRead) => {
      rememberOrder();
      rememberOpenedIssue(workspaceId, issue);
      peekIssue({ id: issue.id, key: issue.key });
    },
    [peekIssue, rememberOrder, workspaceId]
  );

  const endRange = useCallback((): void => {
    rangeLive.current = false;
    rangeAdded.current = new Set();
  }, []);

  const extendRange = (from: string, to: string): void => {
    const start = order.indexOf(from);
    const end = order.indexOf(to);
    const span = order.slice(Math.min(start, end), Math.max(start, end) + 1);
    const kept = new Set(
      [...selected].filter((id) => !rangeAdded.current.has(id))
    );
    rangeAdded.current = new Set(span.filter((id) => !kept.has(id)));
    rangeLive.current = true;
    setSelected(new Set([...kept, ...span]));
  };

  const toggleSelected = useLatestCallback(
    (id: string, range: boolean): void => {
      if (range && anchor !== null && order.includes(anchor)) {
        extendRange(anchor, id);
      } else {
        endRange();
        setSelected((held) => {
          const next = new Set(held);
          if (next.has(id)) next.delete(id);
          else next.add(id);
          return next;
        });
        setAnchor(id);
      }
      setFocusedId(id);
    }
  );

  const selectMany = useCallback(
    (ids: readonly string[], on: boolean) => {
      endRange();
      setSelected((held) => {
        const next = new Set(held);
        for (const id of ids) {
          if (on) next.add(id);
          else next.delete(id);
        }
        return next;
      });
    },
    [endRange]
  );

  const focusOn = (next: string, extend: boolean): void => {
    if (extend) {
      const held =
        rangeLive.current &&
        anchor !== null &&
        order.includes(anchor) &&
        selected.has(anchor)
          ? anchor
          : null;
      if (held === null) endRange();
      const start = held ?? focused ?? next;
      if (held === null) setAnchor(start);
      extendRange(start, next);
    } else {
      endRange();
    }
    scrollOnFocus.current = true;
    setFocusedId(next);
    const issue = byId.get(next);
    if (peekedKey !== null && issue !== undefined && issue.key !== peekedKey)
      peek(issue);
  };

  const move = (step: number, extend: boolean): void => {
    if (order.length === 0) return;
    if (board !== null) {
      const next = boardStep(board, focused, step > 0 ? 'down' : 'up');
      if (next !== undefined) focusOn(next, extend);
      return;
    }
    const at = focused === null ? -1 : order.indexOf(focused);
    const nextIndex =
      at < 0
        ? step > 0
          ? 0
          : order.length - 1
        : Math.min(order.length - 1, Math.max(0, at + step));
    const next = order[nextIndex];
    if (next !== undefined) focusOn(next, extend);
  };

  const moveAcross = (direction: 'left' | 'right'): void => {
    if (board === null) return;
    const next = boardStep(board, focused, direction);
    if (next !== undefined) focusOn(next, false);
  };

  const toggleFocusedLane = (): void => {
    if (swimlanes === null) return;
    const holding =
      focused === null
        ? []
        : swimlanes.filter((lane) =>
            lane.issues.some((issue) => issue.id === focused)
          );
    const openLane = holding.find((lane) => !collapsed.has(`lane/${lane.key}`));
    if (openLane !== undefined && focused !== null) {
      const key = `lane/${openLane.key}`;
      onToggle(key);
      setFoldedLane({ key, issueId: focused });
      setFocusedId(null);
      return;
    }
    const [closedLane] = holding;
    if (closedLane !== undefined) {
      onToggle(`lane/${closedLane.key}`);
      return;
    }
    if (foldedLane !== null && collapsed.has(foldedLane.key)) {
      onToggle(foldedLane.key);
      focusOn(foldedLane.issueId, false);
      setFoldedLane(null);
    }
  };

  const siblingsOf = (id: string): OrderedIssueRead[] => {
    const issuesOf = (ids: readonly string[]): OrderedIssueRead[] =>
      ids.flatMap((each) => {
        const issue = byId.get(each);
        return issue === undefined ? [] : [issue];
      });
    if (board !== null) {
      const cell = board.flat().find((column) => column.includes(id));
      return cell === undefined ? [] : issuesOf(cell);
    }
    const parentId = tree.get(id)?.parentId ?? null;
    const among = (issues: OrderedIssueRead[]): OrderedIssueRead[] =>
      issues.filter(
        (issue) => (tree.get(issue.id)?.parentId ?? null) === parentId
      );
    for (const { group, subs } of listSections) {
      if (collapsed.has(group.key)) continue;
      if (subs === null) {
        if (group.issues.some((issue) => issue.id === id))
          return among(group.issues);
        continue;
      }
      for (const sub of subs) {
        if (collapsed.has(`${group.key}/${sub.key}`)) continue;
        if (sub.issues.some((issue) => issue.id === id))
          return among(sub.issues);
      }
    }
    return [];
  };

  const placeMovers = (
    place: (
      siblings: readonly OrderedIssueRead[],
      movers: readonly string[]
    ) => ManualPlacement[] | null
  ): void => {
    if (focused === null) return;
    if (state.ordering !== 'manual') {
      showToast('Switch ordering to Manual to move issues', 'info');
      return;
    }
    const ids =
      liveSelected.size > 0 ? targets.map((issue) => issue.id) : [focused];
    const keys = new Map<string, string>();
    const handled = new Set<string>();
    for (const id of ids) {
      if (handled.has(id)) continue;
      const siblings = siblingsOf(id);
      const movers = siblings.filter((issue) => ids.includes(issue.id));
      for (const issue of movers) handled.add(issue.id);
      handled.add(id);
      const placements = place(
        siblings,
        movers.map((issue) => issue.id)
      );
      for (const { id: placed, sort_order } of placements ?? [])
        keys.set(placed, sort_order);
    }
    if (keys.size === 0) return;
    update([...keys.keys()], (issue) => {
      const sort_order = keys.get(issue.id);
      return sort_order === undefined ? null : { sort_order };
    });
  };

  const reorder = (step: 1 | -1): void => {
    placeMovers((siblings, movers) =>
      manualStepKeys(siblings, movers, step, state.reverse)
    );
  };

  const reorderToEdge = (edge: 'top' | 'bottom'): void => {
    placeMovers((siblings, movers) =>
      manualEdgeKeys(siblings, movers, edge, state.reverse)
    );
  };

  const focusedNode = focused === null ? undefined : tree.get(focused);
  const onTree =
    board === null &&
    focusedNode !== undefined &&
    (focusedNode.childCount > 0 || focusedNode.parentId !== null);
  const stepTree = (direction: 'left' | 'right'): void => {
    if (focused === null || focusedNode === undefined) return;
    const folded = collapsed.has(foldedParentKey(focused));
    if (direction === 'right') {
      if (focusedNode.childCount === 0) return;
      if (folded) {
        onToggle(foldedParentKey(focused));
        return;
      }
      const child = order[order.indexOf(focused) + 1];
      if (child !== undefined && tree.get(child)?.parentId === focused)
        focusOn(child, false);
      return;
    }
    if (focusedNode.childCount > 0 && !folded) {
      onToggle(foldedParentKey(focused));
      return;
    }
    if (focusedNode.parentId !== null) focusOn(focusedNode.parentId, false);
  };

  const hasRows = order.length > 0;
  useShortcut({
    keys: 'j',
    label: 'Next issue',
    group: 'List',
    enabled: hasRows,
    handler: () => {
      move(1, false);
    },
  });
  useShortcut({
    keys: 'k',
    label: 'Previous issue',
    group: 'List',
    enabled: hasRows,
    handler: () => {
      move(-1, false);
    },
  });
  useShortcut({
    keys: 'shift+j',
    label: 'Extend selection down',
    group: 'List',
    enabled: hasRows,
    handler: () => {
      move(1, true);
    },
  });
  useShortcut({
    keys: 'shift+k',
    label: 'Extend selection up',
    group: 'List',
    enabled: hasRows,
    handler: () => {
      move(-1, true);
    },
  });
  useShortcut({
    keys: 'arrowdown',
    label: 'Next issue',
    group: 'List',
    enabled: hasRows,
    handler: (event) => {
      move(1, event?.shiftKey === true);
    },
  });
  useShortcut({
    keys: 'arrowup',
    label: 'Previous issue',
    group: 'List',
    enabled: hasRows,
    handler: (event) => {
      move(-1, event?.shiftKey === true);
    },
  });
  const canReorder = canEdit && focused !== null;
  useShortcut({
    keys: 'alt+arrowup',
    label: 'Move issue up',
    group: 'List',
    enabled: canReorder,
    handler: () => {
      reorder(-1);
    },
  });
  useShortcut({
    keys: 'alt+arrowdown',
    label: 'Move issue down',
    group: 'List',
    enabled: canReorder,
    handler: () => {
      reorder(1);
    },
  });
  useShortcut({
    keys: 'alt+shift+arrowup',
    label: 'Move issue to top',
    group: 'List',
    enabled: canReorder,
    handler: () => {
      reorderToEdge('top');
    },
  });
  useShortcut({
    keys: 'alt+shift+arrowdown',
    label: 'Move issue to bottom',
    group: 'List',
    enabled: canReorder,
    handler: () => {
      reorderToEdge('bottom');
    },
  });
  const onBoard = board !== null && hasRows;
  useShortcut({
    keys: 'arrowleft',
    label: onBoard ? 'Previous column' : 'Collapse sub-issues',
    group: onBoard ? 'Board' : 'List',
    enabled: onBoard || onTree,
    handler: () => {
      if (onBoard) moveAcross('left');
      else stepTree('left');
    },
  });
  useShortcut({
    keys: 'arrowright',
    label: onBoard ? 'Next column' : 'Expand sub-issues',
    group: onBoard ? 'Board' : 'List',
    enabled: onBoard || onTree,
    handler: () => {
      if (onBoard) moveAcross('right');
      else stepTree('right');
    },
  });
  useShortcut({
    keys: 'x',
    label: 'Select issue',
    scope: 'issue',
    group: 'List',
    enabled: focused !== null,
    handler: () => {
      if (focused !== null) toggleSelected(focused, false);
    },
  });
  useShortcut({
    keys: 'shift+x',
    label: 'Select range',
    scope: 'issue',
    group: 'List',
    enabled: focused !== null,
    handler: () => {
      if (focused !== null) toggleSelected(focused, true);
    },
  });
  useShortcut({
    keys: 'mod+a',
    label: 'Select all',
    group: 'List',
    enabled: hasRows,
    handler: () => {
      endRange();
      setSelected(new Set(order));
    },
  });
  useShortcut({
    keys: 'enter',
    label: 'Open issue',
    group: 'List',
    enabled: focused !== null,
    handler: () => {
      const issue = focused === null ? undefined : byId.get(focused);
      if (issue !== undefined) openIssue(issue);
    },
  });
  useShortcut({
    keys: 'escape',
    label: 'Clear selection',
    group: 'List',
    enabled: liveSelected.size > 0,
    handler: () => {
      endRange();
      setSelected(new Set());
      setAnchor(null);
    },
  });
  const canCommand = canEdit && targets.length > 0;
  const me = context.people.find(
    (person) => person.user_id === context.currentUserId
  );
  const branchNaming = useBranchNaming(context.people, context.currentUserId);
  const openCommand = (
    property: CommandProperty,
    issues: readonly OrderedIssueRead[]
  ): void => {
    setCommand({ property, ids: issues.map((issue) => issue.id) });
  };
  const assignToMe = (
    issues: readonly OrderedIssueRead[],
    toggle = false
  ): void => {
    if (me === undefined) return;
    const mine =
      toggle && issues.every((issue) => issue.assignee_id === me.user_id);
    update(
      issues.map((issue) => issue.id),
      { assignee_id: mine ? null : me.user_id }
    );
  };
  const openParent = (issues: readonly OrderedIssueRead[]): void => {
    setParenting(issues.map((issue) => issue.id));
  };
  const removeParent = (issues: readonly OrderedIssueRead[]): void => {
    update(
      issues.map((issue) => issue.id),
      { parent_id: null }
    );
  };
  const duplicate = async (issue: OrderedIssueRead): Promise<void> => {
    if (duplicateAsks(issue)) {
      setDuplicating(issue.id);
      return;
    }
    const copy = await runDuplicate(workspaceId, issue);
    if (copy === null) return;
    invalidateQueries(queryKey);
    void navigate(duplicatePath(slug, copy));
  };
  const duplicateAsDraft = (issue: OrderedIssueRead): void => {
    void openDuplicateDraft(workspaceId, issue.id, (options) => {
      creator.open({
        ...options,
        onCreated: () => {
          invalidateQueries(queryKey);
        },
      });
    });
  };
  const single = targets.length === 1 ? targets[0] : undefined;
  const canConvert = canEdit && workspaceId !== '';
  const canDraftCopy = canConvert && creator.canCreate;
  const copyIds = (issues: readonly OrderedIssueRead[]): void => {
    copyText(
      issues.map((issue) => issue.key).join(', '),
      issues.length === 1
        ? 'Issue ID copied'
        : `Copied ${String(issues.length)} issue IDs`
    );
  };
  const branchStart = (issue: OrderedIssueRead): BranchStart | undefined =>
    canEdit
      ? {
          issue,
          statuses: context.statuses.filter(
            (status) =>
              status.team_id === undefined || status.team_id === issue.team_id
          ),
          currentUserId: context.currentUserId ?? '',
          apply: (patch) => {
            update([issue.id], patch);
          },
        }
      : undefined;
  const copyUrls = (issues: readonly OrderedIssueRead[]): void => {
    copyText(
      issues.map((issue) => issueUrl(slug, issue.key)).join('\n'),
      issues.length === 1
        ? 'Issue URL copied'
        : `Copied ${String(issues.length)} issue URLs`
    );
  };
  const copyMarkdown = (issue: OrderedIssueRead): void => {
    copyIssueMarkdown(issue, issueUrl(slug, issue.key), context);
  };
  const remove = collection.remove;
  const archive = collection.archive;
  const toggleArchive = (issues: readonly OrderedIssueRead[]): void => {
    if (archive === undefined || issues.length === 0) return;
    const restore = allArchived(issues);
    const ids = issues.map((issue) => issue.id);
    const hides =
      collection.archivedOnly === true
        ? restore
        : !restore && !state.showArchived;
    if (hides) {
      setSelected((held) => {
        const next = new Set(held);
        for (const id of ids) next.delete(id);
        return next;
      });
    }
    void archive(ids, restore);
  };
  useShortcut({
    keys: 'i',
    label: 'Assign to me',
    scope: 'issue',
    enabled: canCommand && me !== undefined,
    handler: () => {
      assignToMe(targets, true);
    },
  });
  useShortcut({
    keys: SET_PARENT_KEYS,
    label: 'Set parent issue…',
    scope: 'issue',
    enabled: canCommand,
    handler: (event) => {
      event?.preventDefault();
      openParent(targets);
    },
  });
  useShortcut({
    keys: '',
    label: 'Remove parent',
    scope: 'issue',
    enabled: canCommand && targets.some((issue) => issue.parent_id !== null),
    handler: () => {
      removeParent(targets);
    },
  });
  useShortcut({
    keys: '',
    label: DUPLICATE_ISSUE_LABEL,
    scope: 'issue',
    enabled: canConvert && single !== undefined,
    handler: () => {
      if (single !== undefined) void duplicate(single);
    },
  });
  useShortcut({
    keys: '',
    label: DUPLICATE_AS_DRAFT_LABEL,
    scope: 'issue',
    enabled: canDraftCopy && single !== undefined,
    handler: () => {
      if (single !== undefined) duplicateAsDraft(single);
    },
  });
  useShortcut({
    keys: '',
    label: `${CONVERT_TO_PROJECT_LABEL}…`,
    scope: 'issue',
    enabled: canConvert && single !== undefined,
    handler: () => {
      if (single !== undefined) setConverting(single.id);
    },
  });
  useShortcut({
    keys: RENAME_ISSUE_KEYS,
    label: 'Rename issue…',
    scope: 'issue',
    enabled: canEdit && single !== undefined,
    handler: (event) => {
      event?.preventDefault();
      if (single !== undefined) setRenaming(single.id);
    },
  });
  useShortcut({
    keys: EDIT_ISSUE_KEYS,
    label: EDIT_ISSUE_LABEL,
    scope: 'issue',
    enabled: canEdit && single !== undefined,
    handler: (event) => {
      event?.preventDefault();
      if (single !== undefined) setRenaming(single.id);
    },
  });
  const canMove = canCommand && workspaceId !== '';
  const openMove = (issues: readonly OrderedIssueRead[]): void => {
    setMoving(issues.map((issue) => issue.id));
  };
  useShortcut({
    keys: MOVE_ISSUE_KEYS,
    label: `${MOVE_ISSUE_LABEL}…`,
    scope: 'issue',
    enabled: canMove,
    handler: (event) => {
      event?.preventDefault();
      openMove(targets);
    },
  });
  useShortcut({
    keys: COPY_ISSUE_ID_KEYS,
    label: 'Copy issue ID',
    scope: 'issue',
    enabled: targets.length > 0,
    handler: () => {
      copyIds(targets);
    },
  });
  useShortcut({
    keys: COPY_ISSUE_URL_KEYS,
    label: 'Copy issue URL',
    scope: 'issue',
    enabled: targets.length > 0,
    handler: () => {
      copyUrls(targets);
    },
  });
  useShortcut({
    keys: COPY_BRANCH_KEYS,
    label: 'Copy git branch name',
    scope: 'issue',
    enabled: single !== undefined,
    handler: (event) => {
      event?.preventDefault();
      if (single !== undefined) {
        copyBranchName(
          single.key,
          single.title,
          branchStart(single),
          branchNaming
        );
      }
    },
  });
  useShortcut({
    keys: '',
    label: COPY_ISSUE_MARKDOWN_LABEL,
    scope: 'issue',
    enabled: single !== undefined,
    handler: () => {
      if (single !== undefined) copyMarkdown(single);
    },
  });
  useShortcut({
    keys: ARCHIVE_ISSUE_KEYS,
    label: allArchived(targets) ? 'Restore issue' : 'Archive issue',
    scope: 'issue',
    enabled: canCommand && archive !== undefined,
    handler: () => {
      toggleArchive(targets);
    },
  });
  useShortcut({
    keys: DELETE_ISSUE_KEYS,
    label: 'Delete issue',
    scope: 'issue',
    enabled: canCommand && remove !== undefined,
    handler: (event) => {
      event?.preventDefault();
      setDeleting(targets);
    },
  });
  useQuickActions({
    workspaceId,
    issues: targets,
    enabled: canCommand,
    write: update,
    cyclesFor: (teamId) => forTeam(teamId).cycles,
  });
  useShortcut({
    keys: 'mod+b',
    label: 'Toggle list and board',
    group: 'List',
    handler: () => {
      onStateChange({
        ...state,
        ...withLayout(state, state.layout === 'board' ? 'list' : 'board'),
      });
    },
  });

  useShortcut({
    keys: TOGGLE_SWIMLANE_KEYS,
    label: 'Fold or unfold swimlane',
    scope: 'page',
    group: 'List',
    enabled: swimlanes !== null,
    handler: toggleFocusedLane,
  });

  useShortcut({
    keys: 'space',
    label: 'Peek issue',
    group: 'List',
    enabled: focused !== null,
    handler: (event) => {
      if (event?.repeat === true) return;
      const issue = focused === null ? undefined : byId.get(focused);
      if (issue === undefined) return;
      peekHold.current = issue.key === peekedKey ? null : Date.now();
      peek(issue);
    },
  });

  useEffect(() => {
    const onKeyUp = (event: KeyboardEvent): void => {
      if (event.key !== ' ' || peekHold.current === null) return;
      if (Date.now() - peekHold.current >= PEEK_HOLD_MS) closePeek();
      peekHold.current = null;
    };
    document.addEventListener('keyup', onKeyUp);
    return () => {
      document.removeEventListener('keyup', onKeyUp);
    };
  }, [closePeek]);

  const presetFor = useCallback(
    (group: IssueGroup): Partial<CreateIssueOptions> => {
      if (group.field === 'status' && createTeamId !== undefined) {
        const status = context.statuses.find(
          (item) =>
            statusGroupKey(item) === group.key &&
            (item.team_id === undefined || item.team_id === createTeamId)
        );
        return status === undefined ? {} : { statusId: status.id };
      }
      if (
        group.field === 'assignee' &&
        group.key !== NONE &&
        context.people.some((person) => person.user_id === group.key)
      ) {
        return { assigneeId: group.key };
      }
      if (
        group.field === 'project' &&
        context.projects.some((project) => project.project_id === group.key)
      ) {
        return { projectId: group.key };
      }
      if (
        group.field === 'cycle' &&
        context.cycles.some(
          (cycle) =>
            cycle.cycle_id === group.key &&
            (createTeamId === undefined || cycle.team_id === createTeamId)
        )
      ) {
        return { cycleId: group.key };
      }
      return {};
    },
    [context, createTeamId]
  );

  const openMenu = useLatestCallback(
    (issue: OrderedIssueRead, x: number, y: number): void => {
      const ids = liveSelected.has(issue.id)
        ? order.filter((id) => liveSelected.has(id))
        : [issue.id];
      setFocusedId(issue.id);
      setMenu({ x, y, ids });
    }
  );
  const closeMenu = useCallback(() => {
    setMenu(null);
  }, []);
  const openStatus = useCallback((issue: OrderedIssueRead) => {
    setFocusedId(issue.id);
    setCommand({ property: 'status', ids: [issue.id] });
  }, []);
  const openQuickMenu = useCallback(
    (issue: OrderedIssueRead, x: number, y: number) => {
      setFocusedId(issue.id);
      setQuick({ id: issue.id, x, y });
    },
    []
  );
  const coarse = useCoarsePointer();
  const refetch = useCallback(() => {
    invalidateQueries(queryKey);
  }, [queryKey]);
  const pullList = usePullToRefresh(
    coarse && state.layout !== 'board',
    refetch
  );

  const createIn = useMemo(() => {
    if (!canEdit || !creator.canCreate) return undefined;
    return (group: IssueGroup, sub?: IssueGroup) => () => {
      creator.open({
        ...(createTeamId === undefined ? {} : { teamId: createTeamId }),
        ...(createProjectId === undefined
          ? {}
          : { projectId: createProjectId }),
        ...(createCycleId === undefined ? {} : { cycleId: createCycleId }),
        ...presetFor(group),
        ...(sub === undefined ? {} : presetFor(sub)),
        onCreated: () => {
          invalidateQueries(queryKey);
        },
      });
    };
  }, [
    canEdit,
    creator,
    createTeamId,
    createProjectId,
    createCycleId,
    presetFor,
    queryKey,
  ]);

  const filterFor = useCallback(
    (field: FilterField): ((value: string) => void) | undefined => {
      const allowed = filterFields ?? filterFieldsFor(context);
      if (!allowed.includes(field)) return undefined;
      return (value: string) => {
        onStateChange({
          ...state,
          filters: narrowFilters(
            state.filters,
            field,
            filterValuesFor(field, value, context)
          ),
        });
      };
    },
    [filterFields, context, onStateChange, state]
  );

  const named = useMilestoneContext(
    context,
    state.visible.includes('milestone')
  );
  const milestones = named.milestones;
  const refreshCustomers = useCallback(
    (issueId: string): void => {
      invalidateQueries(workspaceCustomerRequestsKey(workspaceId));
      invalidateQueries(customersKey(workspaceId));
      invalidateQueries(
        targetCustomerRequestsKey(workspaceId, 'issue', issueId)
      );
    },
    [workspaceId]
  );

  const moveCustomer = useCallback(
    (issue: OrderedIssueRead, move: CustomerMove): void => {
      if (move.add !== undefined) {
        createCustomerRequest(workspaceId, 'issue', issue.id, {
          customer_id: move.add,
        })
          .then(() => {
            refreshCustomers(issue.id);
          })
          .catch((caught: unknown) => {
            showToast(
              errorMessage(caught, 'Could not add the customer request.'),
              'error'
            );
          });
      }
      if (move.remove !== undefined) {
        setWithdrawing({ issue, customerId: move.remove });
      }
    },
    [workspaceId, refreshCustomers]
  );

  const withdrawRequest = async (
    issue: OrderedIssueRead,
    customerId: string
  ): Promise<void> => {
    const held = (customerRequests?.requests ?? []).filter(
      (request) =>
        request.target_id === issue.id && request.customer_id === customerId
    );
    try {
      await Promise.all(
        held.map((request) =>
          deleteCustomerRequest(workspaceId, customerId, request.request_id)
        )
      );
    } catch (caught) {
      showToast(
        errorMessage(caught, 'Could not remove the customer request.'),
        'error'
      );
    }
    refreshCustomers(issue.id);
  };

  const listsPending =
    lists.statusesOnly === true && lists.read.status === 'pending';
  const env = useMemo<IssueViewEnv>(
    () => ({
      slug,
      state,
      context,
      forTeam,
      listsPending,
      scaleFor,
      countsUnestimated,
      ...(estimateOptionsFor === undefined ? {} : { estimateOptionsFor }),
      ...(teamNameFor === undefined ? {} : { teamNameFor }),
      canEdit,
      ...(canEditIssue === undefined ? {} : { canEditIssue }),
      update,
      queryKey,
      ...(byCustomer && workspaceId !== '' ? { moveCustomer } : {}),
      createLabel,
      selected: liveSelected,
      focus: setFocusedId,
      toggleSelected,
      selectMany,
      peek,
      openMenu,
      openStatus,
      openQuickMenu,
      onOpen: rememberOrder,
      filterFor,
      milestones,
      parentOf,
      ...(rowNote === undefined ? {} : { rowNote }),
      ...(groupLoad === undefined ? {} : { groupLoad }),
      ...(listLoad === undefined ? {} : { listLoad }),
    }),
    [
      slug,
      state,
      context,
      forTeam,
      listsPending,
      scaleFor,
      countsUnestimated,
      estimateOptionsFor,
      teamNameFor,
      canEdit,
      canEditIssue,
      update,
      queryKey,
      byCustomer,
      workspaceId,
      moveCustomer,
      createLabel,
      liveSelected,
      toggleSelected,
      selectMany,
      peek,
      openMenu,
      openStatus,
      openQuickMenu,
      rememberOrder,
      filterFor,
      milestones,
      parentOf,
      rowNote,
      groupLoad,
      listLoad,
    ]
  );

  const values = usePropertyValues(targets, env, canCommand);
  usePublishIssueSubject(subjectOf(targets), values);

  const resolve = (ids: readonly string[]): OrderedIssueRead[] =>
    ids
      .map((id) => byId.get(id))
      .filter((issue): issue is OrderedIssueRead => issue !== undefined);
  const commandIssues = command === null ? [] : resolve(command.ids);
  const parentIssues = parenting === null ? [] : resolve(parenting);
  const [convertIssue] = converting === null ? [] : resolve([converting]);
  const [duplicateTarget] = duplicating === null ? [] : resolve([duplicating]);
  const [renameIssue] = renaming === null ? [] : resolve([renaming]);
  const [quickIssue] = quick === null ? [] : resolve([quick.id]);
  const [relationIssue] = relating === null ? [] : resolve([relating.id]);
  const movingIssues = moving === null ? [] : resolve(moving);
  const menuIssues = menu === null ? [] : resolve(menu.ids);
  const menuSingle = menuIssues.length === 1 ? menuIssues[0] : undefined;
  const openInNewTab = desktopOpenInNewTab();

  const iconClass = 'h-3.5 w-3.5';
  const bulkMenu: BulkBarMenuItem[][] = [
    canEdit
      ? [
          ...(canMove
            ? [
                {
                  id: 'move',
                  label: `${MOVE_ISSUE_LABEL}…`,
                  icon: <LuUsers className={iconClass} />,
                  keys: MOVE_ISSUE_KEYS,
                  onSelect: () => {
                    openMove(targets);
                  },
                },
              ]
            : []),
          {
            id: 'cycle',
            label: 'Cycle',
            icon: <LuRefreshCw className={iconClass} />,
            keys: PROPERTY_KEYS.cycle,
            onSelect: () => {
              openCommand('cycle', targets);
            },
          },
          {
            id: 'project',
            label: 'Project',
            icon: <LuHexagon className={iconClass} />,
            keys: PROPERTY_KEYS.project,
            onSelect: () => {
              openCommand('project', targets);
            },
          },
          {
            id: 'dueDate',
            label: 'Due date',
            icon: <LuCalendar className={iconClass} />,
            keys: PROPERTY_KEYS.dueDate,
            onSelect: () => {
              openCommand('dueDate', targets);
            },
          },
          {
            id: 'parent',
            label: 'Set parent…',
            icon: <LuCornerUpLeft className={iconClass} />,
            keys: SET_PARENT_KEYS,
            onSelect: () => {
              openParent(targets);
            },
          },
        ]
      : [],
    workspaceId === ''
      ? []
      : [
          {
            id: 'subscribe',
            label: 'Subscribe',
            icon: <LuBell className={iconClass} />,
            onSelect: () => {
              void setSubscriptions(workspaceId, targets, true);
            },
          },
          {
            id: 'unsubscribe',
            label: 'Unsubscribe',
            icon: <LuBellOff className={iconClass} />,
            onSelect: () => {
              void setSubscriptions(workspaceId, targets, false);
            },
          },
        ],
    [
      {
        id: 'copyIds',
        label: 'Copy IDs',
        icon: <LuCopy className={iconClass} />,
        keys: COPY_ISSUE_ID_KEYS,
        onSelect: () => {
          copyIds(targets);
        },
      },
      {
        id: 'copyUrls',
        label: 'Copy links',
        icon: <LuLink2 className={iconClass} />,
        keys: COPY_ISSUE_URL_KEYS,
        onSelect: () => {
          copyUrls(targets);
        },
      },
    ],
  ];

  const statusesOnly = lists.statusesOnly === true;
  const configFailed = lists.read.status === 'error';
  const listsFailed = configFailed && !statusesOnly;
  const loading =
    !listsFailed &&
    ((lists.isLoading && !statusesOnly) ||
      (collection.isLoading && loaded.length === 0));
  const placeholderShown = useDelayedPending(loading);
  const estimates = targets.some((issue) => scaleFor(issue.team_id) !== 'off');

  const listsError = configFailed ? (
    <div className="px-4 py-4 lg:px-6">
      <LoadError
        message="Couldn't load the statuses, labels and members of these teams."
        onRetry={lists.read.retry}
      />
    </div>
  ) : null;

  let body: React.ReactNode;
  if (listsFailed) {
    body = listsError;
  } else if (loading) {
    body = (
      <div
        className={cn('px-4 py-3 lg:px-6', !placeholderShown && 'invisible')}
        data-pending={placeholderShown ? 'shown' : 'held'}
      >
        <SkeletonRows count={8} label="Loading issues" />
      </div>
    );
  } else if (
    collection.error !== null &&
    collection.error !== undefined &&
    loaded.length === 0
  ) {
    body = (
      <div className="px-4 py-4 lg:px-6">
        <ErrorAlert
          message={errorMessage(
            collection.error,
            'Could not load these issues.'
          )}
        />
      </div>
    );
  } else if (sorted.length === 0 && state.layout === 'list' && !groupsUnread) {
    const filtered =
      state.filters.length > 0 ||
      state.groups.length > 0 ||
      state.q.trim() !== '';
    const hiddenDone =
      state.completed === 'all'
        ? 0
        : shownIssues(loaded, { showSubIssues, completed: 'all' }, context)
            .length;
    const mayCreate =
      !filtered &&
      loaded.length === 0 &&
      createTeamId !== undefined &&
      canEdit &&
      creator.canCreate;
    const firstIssue =
      mayCreate && createProjectId === undefined && createCycleId === undefined;
    const showDone =
      hiddenDone > 0 ? (
        <div className="flex flex-col items-center gap-2">
          <p className="text-xs text-text-faint">
            {hiddenDone === 1
              ? '1 completed issue is hidden by the display options.'
              : `${String(hiddenDone)} completed issues are hidden by the display options.`}
          </p>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              onStateChange({ ...state, completed: 'all' });
            }}
          >
            Show completed issues
          </Button>
        </div>
      ) : null;
    const primary = filtered ? (
      <EmptyStateButton
        label="Clear filters"
        variant="secondary"
        onClick={() => {
          onStateChange({
            ...state,
            filters: [],
            match: 'all',
            groups: [],
            q: '',
          });
        }}
      />
    ) : mayCreate ? (
      <EmptyStateButton
        label="Create issue"
        keys="c"
        onClick={() => {
          creator.open({
            teamId: createTeamId,
            ...(createProjectId === undefined
              ? {}
              : { projectId: createProjectId }),
            ...(createCycleId === undefined ? {} : { cycleId: createCycleId }),
            onCreated: () => {
              invalidateQueries(queryKey);
            },
          });
        }}
      />
    ) : null;
    body = (
      <EmptyState
        message={
          filtered
            ? 'No results'
            : firstIssue
              ? 'No issues in this team yet. Create the first one to get started.'
              : emptyMessage
        }
        className="m-6"
        action={
          showDone === null && primary === null ? undefined : (
            <div className="flex flex-col items-center gap-4">
              {showDone}
              {primary}
            </div>
          )
        }
      />
    );
  } else if (state.layout === 'board') {
    body = (
      <BoardLayout
        issues={sorted}
        collapsed={collapsed}
        onToggle={onToggle}
        onStateChange={onStateChange}
        createIn={createIn}
        statusCategories={statusCategories}
      />
    );
  } else {
    body = (
      <div
        ref={pullList.ref}
        className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-y-contain pb-20"
      >
        <PullIndicator pull={pullList.pull} refreshing={pullList.refreshing} />
        {pagedAhead && (
          <p className="px-4 pt-2 text-xs text-text-faint lg:px-6">
            Each group holds and sorts the issues loaded so far.
          </p>
        )}
        <ListRows
          sections={sections}
          collapsed={collapsed}
          onToggle={onToggle}
          onFoldMany={onFoldMany}
          nest={nest}
          createIn={createIn}
          onStateChange={onStateChange}
        />
        {listLoad !== undefined && (
          <GroupLoadFoot load={listLoad} label="this list" />
        )}
        {footer}
      </div>
    );
  }

  return (
    <IssueViewProviders env={env} focus={focusStore}>
      <StatusPositionKeys
        issues={targets}
        enabled={canCommand}
        statusesFor={(teamId) =>
          forTeam(teamId).statuses.filter(
            (status) =>
              status.team_id === undefined || status.team_id === teamId
          )
        }
        write={update}
      />
      {RELATION_COMMANDS.map((relation) => (
        <PropertyShortcut
          key={relation.type}
          keys={relation.keys}
          label={`${relation.label}…`}
          enabled={canCommand && single !== undefined && workspaceId !== ''}
          onRun={() => {
            if (single !== undefined) {
              setRelating({ id: single.id, type: relation.type });
            }
          }}
        />
      ))}
      {PROPERTIES.map(({ property, label }) => (
        <PropertyShortcut
          key={property}
          keys={PROPERTY_KEYS[property]}
          label={label}
          enabled={
            canCommand &&
            (property !== 'milestone' || context.milestones !== undefined)
          }
          onRun={() => {
            openCommand(property, targets);
          }}
        />
      ))}
      <div
        className="flex min-h-0 flex-1 flex-col"
        onMouseLeave={() => {
          if (peekedKey === null) setFocusedId(null);
        }}
      >
        {!listsFailed && listsError}
        {body}
      </div>
      {command !== null && commandIssues.length > 0 && (
        <PropertyCommand
          property={command.property}
          issues={commandIssues}
          onClose={() => {
            setCommand(null);
          }}
        />
      )}
      {parenting !== null && parentIssues.length > 0 && (
        <SetParentDialog
          issues={parentIssues}
          onPick={(parentId) => {
            update(
              parentIssues.map((issue) => issue.id),
              { parent_id: parentId }
            );
          }}
          onClose={() => {
            setParenting(null);
          }}
        />
      )}
      {duplicateTarget !== undefined && (
        <DuplicateIssueDialog
          workspaceId={workspaceId}
          issue={duplicateTarget}
          onClose={() => {
            setDuplicating(null);
          }}
          onDuplicated={(copy) => {
            invalidateQueries(queryKey);
            void navigate(duplicatePath(slug, copy));
          }}
        />
      )}
      {convertIssue !== undefined && (
        <ConvertToProjectDialog
          workspaceId={workspaceId}
          issue={convertIssue}
          onClose={() => {
            setConverting(null);
          }}
          onConverted={(result) => {
            invalidateQueries(queryKey);
            void navigate(convertedPath(slug, result));
          }}
        />
      )}
      {relating !== null && relationIssue !== undefined && (
        <AddRelationDialog
          workspaceId={workspaceId}
          issueId={relationIssue.id}
          open
          initialType={relating.type}
          onClose={() => {
            setRelating(null);
          }}
          onLinked={() => {
            invalidateQueries(queryKey);
          }}
        />
      )}
      {moving !== null && movingIssues.length > 0 && (
        <SelectionMoveDialog
          open
          workspaceId={workspaceId}
          workspaceRole={workspace?.role}
          issues={movingIssues}
          onClose={() => {
            setMoving(null);
          }}
          onMoved={() => {
            invalidateQueries(queryKey);
          }}
        />
      )}
      {renameIssue !== undefined && (
        <RenameIssueDialog
          issueKey={renameIssue.key}
          title={renameIssue.title}
          onRename={(title) => {
            update([renameIssue.id], { title });
          }}
          onClose={() => {
            setRenaming(null);
          }}
        />
      )}
      {deleting !== null && remove !== undefined && (
        <ConfirmDeleteIssuesDialog
          issues={deleting}
          onClose={() => {
            setDeleting(null);
          }}
          onConfirm={async () => {
            const ids = deleting.map((issue) => issue.id);
            setSelected((held) => {
              const next = new Set(held);
              for (const id of ids) next.delete(id);
              return next;
            });
            await remove(ids);
          }}
        />
      )}
      {withdrawing !== null && (
        <ConfirmRemoveCustomerRequestDialog
          issue={withdrawing.issue}
          customerName={
            context.customers?.find(
              (customer) => customer.id === withdrawing.customerId
            )?.name ?? 'this customer'
          }
          onClose={() => {
            setWithdrawing(null);
          }}
          onConfirm={() =>
            withdrawRequest(withdrawing.issue, withdrawing.customerId)
          }
        />
      )}
      {quick !== null && quickIssue !== undefined && (
        <IssueQuickMenu
          x={quick.x}
          y={quick.y}
          issue={quickIssue}
          workspaceId={workspaceId}
          meId={me?.user_id}
          canEdit={
            canEdit && (canEditIssue === undefined || canEditIssue(quickIssue))
          }
          onAssignToMe={() => {
            assignToMe([quickIssue], true);
          }}
          onPriority={() => {
            openCommand('priority', [quickIssue]);
          }}
          onClose={() => {
            setQuick(null);
          }}
        />
      )}
      {menu !== null && menuIssues.length > 0 && (
        <IssueRowMenu
          x={menu.x}
          y={menu.y}
          issues={menuIssues}
          canEdit={canEdit}
          estimates={menuIssues.some(
            (issue) => scaleFor(issue.team_id) !== 'off'
          )}
          milestones={context.milestones !== undefined}
          onProperty={(property) => {
            openCommand(property, menuIssues);
          }}
          onSetParent={() => {
            openParent(menuIssues);
          }}
          onRemoveParent={
            menuIssues.some((issue) => issue.parent_id !== null)
              ? () => {
                  removeParent(menuIssues);
                }
              : undefined
          }
          onAssignToMe={
            me === undefined
              ? undefined
              : () => {
                  assignToMe(menuIssues);
                }
          }
          onDuplicate={
            canConvert && menuSingle !== undefined
              ? () => {
                  void duplicate(menuSingle);
                }
              : undefined
          }
          onDuplicateAsDraft={
            canDraftCopy && menuSingle !== undefined
              ? () => {
                  duplicateAsDraft(menuSingle);
                }
              : undefined
          }
          onConvertToProject={
            canConvert && menuSingle !== undefined
              ? () => {
                  setConverting(menuSingle.id);
                }
              : undefined
          }
          onRelation={
            menuSingle !== undefined && workspaceId !== ''
              ? (type) => {
                  setRelating({ id: menuSingle.id, type });
                }
              : undefined
          }
          onCopyId={() => {
            copyIds(menuIssues);
          }}
          onCopyUrl={() => {
            copyUrls(menuIssues);
          }}
          onCopyBranch={
            menuSingle === undefined
              ? undefined
              : () => {
                  copyBranchName(
                    menuSingle.key,
                    menuSingle.title,
                    branchStart(menuSingle),
                    branchNaming
                  );
                }
          }
          onCopyMarkdown={
            menuSingle === undefined
              ? undefined
              : () => {
                  copyMarkdown(menuSingle);
                }
          }
          onOpen={
            menuSingle === undefined
              ? undefined
              : () => {
                  openIssue(menuSingle);
                }
          }
          onOpenInNewTab={
            openInNewTab === null
              ? undefined
              : () => {
                  for (const issue of menuIssues) {
                    openInNewTab(issuePath(slug, issue.key));
                  }
                }
          }
          onPeek={
            menuSingle === undefined
              ? undefined
              : () => {
                  peek(menuSingle);
                }
          }
          onArchive={
            archive === undefined
              ? undefined
              : () => {
                  toggleArchive(menuIssues);
                }
          }
          onDelete={
            remove === undefined
              ? undefined
              : () => {
                  setDeleting(menuIssues);
                }
          }
          onClose={closeMenu}
          keys={PROPERTY_KEYS}
        />
      )}
      <BulkBar
        count={liveSelected.size}
        estimates={estimates}
        milestones={context.milestones !== undefined}
        archived={allArchived(targets)}
        keys={PROPERTY_KEYS}
        more={bulkMenu}
        onProperty={(property) => {
          openCommand(property, targets);
        }}
        onArchive={
          canEdit && archive !== undefined
            ? () => {
                toggleArchive(targets);
              }
            : undefined
        }
        onDelete={
          canEdit && remove !== undefined
            ? () => {
                setDeleting(targets);
              }
            : undefined
        }
        onClear={() => {
          endRange();
          setSelected(new Set());
          setAnchor(null);
        }}
      />
    </IssueViewProviders>
  );
};

export default IssueListView;
