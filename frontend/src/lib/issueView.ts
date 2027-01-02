/**
 * The state an issue list or board is drawn from: the filters, the grouping,
 * the ordering, the visible properties and the layout. It lives in the URL so
 * a view can be linked, reloaded and stepped back through, and it round trips
 * to a saved view so "Save view" stores exactly what is on screen.
 *
 * Everything here is pure: parsing, writing, the list query it runs, the
 * saved view it becomes, and the grouping and ordering of the rows it reads.
 */

import { NONE, orderBetween, type IssueListFilters } from '../api/issues';
import type { IssueListSort, OrderedIssueRead } from '../api/issues';
import { viewFilterToQuery } from '../api/views';
import type {
  CompletedWindow,
  SavedViewDisplayCreate,
  SavedViewDisplayRead,
  SavedViewFilter,
  SavedViewLook,
  ViewGroupHeader,
  ViewLayout,
  ViewVisibleProperty,
} from '../api/views';
import type {
  CycleRead,
  IssuePriority,
  IssueRead,
  LabelRead,
  MilestoneRead,
  ProjectRead,
  SlaStatus,
  StatusCategory,
  StatusRead,
  ViewGroupBy,
} from '../types/Api';
import { isDayBound, resolveDayBound, utcToday } from './filterDays';
import { PRIORITIES, PRIORITY_LABELS } from './issueDisplay';
import {
  allowsMultiple,
  isLabelGroup,
  pickableLabels,
  replacedSiblings,
} from './labelGroups';
import {
  currentCycleIds,
  FOCUS_FIELD,
  FOCUS_SECTION_LABELS,
  FOCUS_SECTIONS,
  focusSectionOf,
  orderWithinFocus,
  type FocusSection,
} from './focusGrouping';
import { completionPercent, progressPercent } from './planningDisplay';
import { personLabel, type Assignable } from './issuePeople';
import { STATUS_CATEGORY_ORDER } from './propertyOptions';
import { liveSlaStatus, SLA_STATUS_LABELS, slaEffectiveDeadline } from './sla';
import { statusLook, TRIAGE_LOOK, type StatusLook } from './statusAppearance';
import {
  shownStatusId,
  TRIAGE_GROUP_KEY,
  TRIAGE_STATUS_ID,
  TRIAGE_STATUS_NAME,
  triageStatusFor,
} from './triageStatus';

/**
 * A property an issue list can be grouped by, `none`, or the client-only
 * Focus grouping My issues > Assigned offers, which no saved view stores.
 */
export type GroupField = ViewGroupBy | 'none' | typeof FOCUS_FIELD;

/** A grouping a saved view or a team default can store: anything but Focus. */
export type StorableGroupField = Exclude<GroupField, typeof FOCUS_FIELD>;

/** Whether a state groups or sub-groups by Focus, which a saved view refuses. */
export const usesFocusGrouping = (
  state: Pick<ViewState, 'groupBy' | 'subGroupBy'>
): boolean => state.groupBy === FOCUS_FIELD || state.subGroupBy === FOCUS_FIELD;

/** A grouping by one label group, `label_group:<id>` naming the group label. */
export type LabelGroupField = `label_group:${string}`;

/** A grouping by a fixed property rather than by a label group. */
export type GroupProperty = Exclude<GroupField, LabelGroupField>;

const LABEL_GROUP_PREFIX = 'label_group:';

/** Whether a grouping is by one label group. */
export const isLabelGroupField = (field: string): field is LabelGroupField =>
  field.startsWith(LABEL_GROUP_PREFIX) &&
  field.length > LABEL_GROUP_PREFIX.length;

/** The grouping by the label group with this id. */
export const labelGroupField = (groupId: string): LabelGroupField =>
  `${LABEL_GROUP_PREFIX}${groupId}`;

export type { CompletedWindow };

/** The properties a list can be filtered on. */
export type FilterField =
  | 'status'
  | 'assignee'
  | 'creator'
  | 'subscriber'
  | 'priority'
  | 'label'
  | 'estimate'
  | 'team'
  | 'project'
  | 'milestone'
  | 'cycle'
  | 'cycle_added'
  | 'cycle_added_at'
  | 'parent'
  | 'sub_issues'
  | 'content'
  | 'created'
  | 'updated'
  | 'completed'
  | 'due'
  | 'sla'
  | 'blocked'
  | 'blocking'
  | 'relation'
  | 'customer'
  | 'customer_status'
  | 'customer_tier'
  | 'customer_revenue'
  | 'customer_size'
  | 'customer_requests'
  | 'customer_important'
  | 'release';

/**
 * Whether a filter keeps or excludes the issues matching its values, or, for
 * a date field, whether it keeps the days before or after its one value, or,
 * for a number field, whether its one value is a lower or an upper bound. A
 * label filter can also keep only the issues carrying `all` of its values.
 */
export type FilterOp =
  'is' | 'is_not' | 'all' | 'before' | 'after' | 'at_least' | 'at_most';

/** How a set of conditions combines: every one must hold, or any one. */
export type FilterMatch = 'all' | 'any';

/**
 * A group of conditions combined on its own, standing as one condition of
 * the whole filter. The bar edits one level of groups, and "match any"
 * wraps the conditions in one more.
 */
export interface FilterGroup {
  match: FilterMatch;
  filters: FilterClause[];
}

/** The most groups a filter carries, the server's own bound. */
export const MAX_FILTER_GROUPS = 10;

/** The fields that hold one yes or no, sent as `true` or `false`. */
export const BOOLEAN_FIELDS: ReadonlySet<FilterField> = new Set([
  'sub_issues',
  'blocked',
  'blocking',
  'customer_important',
]);

/** The fields that take free text matched against an issue's title and description. */
export const TEXT_FIELDS: ReadonlySet<FilterField> = new Set(['content']);

/** Whether a field takes free text rather than a set of values. */
export const isTextField = (field: FilterField): boolean =>
  TEXT_FIELDS.has(field);

/** The team filter value that stands for the viewer's own teams, resolved per viewer. */
export const MY_TEAMS = 'my_teams';

/** Cycle values the server resolves per team when the list runs. */
export const RELATIVE_CYCLES = ['current', 'next', 'previous'] as const;

/**
 * When an issue joined its cycle: planned, before the cycle began or within
 * its first day, or after the start, later than that.
 */
export const CYCLE_ADDED_PHASES = ['planned', 'after_start'] as const;

/** One value of the "Added to cycle" filter. */
export type CycleAddedPhase = (typeof CYCLE_ADDED_PHASES)[number];

/** How each "Added to cycle" value reads in the interface. */
export const CYCLE_ADDED_LABELS: Record<CycleAddedPhase, string> = {
  planned: 'Planned',
  after_start: 'After start',
};

/**
 * The fields only the server can decide, because the row a client holds does
 * not carry the links they read.
 */
const SERVER_ONLY_FIELDS: ReadonlySet<FilterField> = new Set([
  'subscriber',
  'cycle_added',
  'blocking',
  'relation',
  'customer',
  'customer_status',
  'customer_tier',
  'customer_revenue',
  'customer_size',
  'customer_requests',
  'customer_important',
  'release',
]);

/**
 * The filters that read the customers asking for an issue, offered only
 * where the reader may see customers.
 */
export const CUSTOMER_FILTER_FIELDS: ReadonlySet<FilterField> = new Set([
  'customer',
  'customer_status',
  'customer_tier',
  'customer_revenue',
  'customer_size',
  'customer_requests',
  'customer_important',
]);

/**
 * The fields filtered by a whole number bound, at least or at most, rather
 * than a set of values: an asking customer's revenue or size, or how many
 * customer requests an issue carries.
 */
export const NUMBER_FIELDS: ReadonlySet<FilterField> = new Set([
  'customer_revenue',
  'customer_size',
  'customer_requests',
]);

/** Whether a field takes a whole number bound rather than a set of values. */
export const isNumberField = (field: FilterField): boolean =>
  NUMBER_FIELDS.has(field);

/** The largest bound a number filter takes, the server's own limit. */
export const MAX_FILTER_NUMBER = 10 ** 15;

/** Whether a number filter's text is a bound the server takes: digits only, 0 to the limit. */
export const isFilterNumber = (text: string): boolean =>
  /^\d{1,16}$/.test(text) && Number(text) <= MAX_FILTER_NUMBER;

/** The fields filtered by a day bound rather than a set of values. */
export const DATE_FIELDS: ReadonlySet<FilterField> = new Set([
  'created',
  'updated',
  'completed',
  'due',
  'cycle_added_at',
]);

/** Whether a field takes a day bound rather than a set of values. */
export const isDateField = (field: FilterField): boolean =>
  DATE_FIELDS.has(field);

/** One filter: a property, whether it keeps or excludes, and any of its values. */
export interface FilterClause {
  field: FilterField;
  op: FilterOp;
  values: string[];
}

/** Every completed window, in the order the display menu offers them. */
export const COMPLETED_WINDOWS: CompletedWindow[] = [
  'all',
  'past_week',
  'past_month',
  'none',
];

/** How a completed window reads in the interface. */
export const COMPLETED_WINDOW_LABELS: Record<CompletedWindow, string> = {
  all: 'All',
  past_week: 'Past week',
  past_month: 'Past month',
  none: 'None',
};

/** Every group header figure, in the order the display menu offers them. */
export const GROUP_HEADERS: ViewGroupHeader[] = ['count', 'estimate'];

/** How a group header figure reads in the display menu. */
export const GROUP_HEADER_LABELS: Record<ViewGroupHeader, string> = {
  count: 'Issue count',
  estimate: 'Total estimate',
};

const isGroupHeader = (value: string | null): value is ViewGroupHeader =>
  value !== null && (GROUP_HEADERS as string[]).includes(value);

/** The days each bounded completed window reaches back. */
const WINDOW_DAYS: Partial<Record<CompletedWindow, number>> = {
  past_week: 7,
  past_month: 30,
};

/** How a completed window sits in the URL's `done` parameter. */
const DONE_PARAMS: Record<CompletedWindow, string> = {
  all: '1',
  past_week: 'week',
  past_month: 'month',
  none: '0',
};

/** Reads the URL's `done` parameter back into a completed window. */
const parseDone = (value: string): CompletedWindow | undefined =>
  COMPLETED_WINDOWS.find((window) => DONE_PARAMS[window] === value);

/** Everything a list or board is drawn from. */
export interface ViewState {
  filters: FilterClause[];
  /** How the top level filters and groups combine. */
  match: FilterMatch;
  /** Groups of filters, each combined on its own and standing as one filter. */
  groups: FilterGroup[];
  /** Free text the list route matches, kept when a saved view carries it. */
  q: string;
  groupBy: GroupField;
  subGroupBy: GroupField;
  ordering: IssueListSort;
  /** True to read the ordering backwards, issues lacking its value still last. */
  reverse: boolean;
  /**
   * True to sort completed and canceled issues by when they closed, newest
   * first, after the open ones, whatever the ordering.
   */
  completedByRecency: boolean;
  visible: ViewVisibleProperty[];
  layout: ViewLayout;
  showEmpty: boolean;
  /** False to leave out issues that sit under a parent. */
  showSubIssues: boolean;
  /**
   * Which issues in a completed or canceled status show: all of them, those
   * closed in the past week or month, or none.
   */
  completed: CompletedWindow;
  /** True to list archived issues, which every list and board leaves out by default. */
  showArchived: boolean;
  /** What each group header reads beside its name: the issue count or the total estimate. */
  groupHeader: ViewGroupHeader;
  /**
   * The groups, swimlanes and board columns folded away, as the list's own
   * keys. A saved view keeps them; a list that is not a saved view keeps them
   * per person apart from this state, so there they stay empty.
   */
  collapsed: string[];
}

/**
 * The change that switches a view to `layout`. A board shows its empty
 * columns and needs a grouping to lay them out by, so switching to one turns
 * both on; switching to a list turns empty groups off again.
 */
export const withLayout = (
  state: ViewState,
  layout: ViewLayout
): Partial<ViewState> => ({
  layout,
  showEmpty: layout === 'board',
  ...(layout === 'board' && state.groupBy === 'none'
    ? { groupBy: 'status' as const }
    : {}),
});

/** A status with the team it belongs to, for a list that spans teams. */
export interface ScopedStatus extends StatusRead {
  team_id?: string;
}

/** A label with the team it belongs to, for a list that spans teams. */
export interface ScopedLabel extends LabelRead {
  team_id?: string;
  /** The name of the label group it sits in, so like named labels of two groups stay apart. */
  group_name?: string;
}

/** The lists ids are resolved against when grouping and labelling. */
export interface IssueContext {
  statuses: ScopedStatus[];
  labels: ScopedLabel[];
  people: Assignable[];
  projects: ProjectRead[];
  cycles: CycleRead[];
  /**
   * The milestones of the one project a list is scoped to, in their manual
   * order. Only a project's own list carries them, so grouping and filtering
   * by milestone is offered there and nowhere else.
   */
  milestones?: MilestoneRead[];
  /** The signed in person, listed first and marked in pickers. */
  currentUserId?: string;
  /**
   * The teams a list spans. Only a list over more than one team offers a team
   * filter, since a single team's list already fixes it.
   */
  teams?: { id: string; name: string; key?: string; isMember?: boolean }[];
  /**
   * The issues a list holds that other rows name as their parent, so a
   * grouping by parent issue heads each group with its key and title.
   */
  parents?: ReadonlyMap<string, ParentRef>;
  /**
   * The workspace's customers. Guests may not read customers, so a list
   * offers the customer filter and grouping only when this is set.
   */
  customers?: IssueCustomer[];
  /**
   * The workspace's customer statuses, which the customer status filter
   * offers and its chips name. Set alongside `customers`.
   */
  customerStatuses?: IssueCustomerField[];
  /** The workspace's customer tiers, for the customer tier filter. */
  customerTiers?: IssueCustomerField[];
  /**
   * The customers that requested each issue, by issue id, so a grouping by
   * customer places an issue under every customer that asked for it.
   */
  customerRequests?: ReadonlyMap<string, readonly string[]>;
  /**
   * The releases the reader can see. A list offers the release filter and
   * grouping only once they are read.
   */
  releases?: IssueRelease[];
  /**
   * The releases carrying each issue, by issue id, so a grouping by release
   * places an issue under every release that shipped it.
   */
  issueReleases?: ReadonlyMap<string, readonly string[]>;
}

/** A release as a list groups, filters and labels by it. */
export interface IssueRelease {
  id: string;
  name: string;
  teamId: string;
  /** Where its furthest stage sits in the team's pipeline, -1 for none. */
  stagePosition: number;
  createdAt: string;
  /** The name of the furthest stage it reached, if any. */
  stageName?: string;
}

/** A customer as a list groups and filters by it. */
export interface IssueCustomer {
  id: string;
  name: string;
  revenue?: number | null;
  requestCount?: number;
}

/** A customer status or tier as the customer filters offer and name it. */
export interface IssueCustomerField {
  id: string;
  name: string;
  color?: string | null;
}

/** How a parent issue heads its group: its key and title. */
export interface ParentRef {
  key: string;
  title: string;
}

/** The parents named by the rows of a list, from the rows the list holds. */
export const parentsIn = (
  issues: readonly Pick<IssueRead, 'id' | 'key' | 'title' | 'parent_id'>[]
): Map<string, ParentRef> => {
  const named = new Set(
    issues
      .map((issue) => issue.parent_id)
      .filter((id): id is string => id !== null)
  );
  const parents = new Map<string, ParentRef>();
  for (const issue of issues) {
    if (named.has(issue.id)) {
      parents.set(issue.id, { key: issue.key, title: issue.title });
    }
  }
  return parents;
};

/** The fields a list can be grouped by, in menu order. */
export const GROUP_FIELDS: GroupField[] = [
  'status',
  'assignee',
  'priority',
  'label',
  'project',
  'milestone',
  'cycle',
  'parent',
  'team',
  'sla',
  'customer',
  'release',
  'none',
];

/**
 * The groupings a board column can be dragged into, because the property is
 * one an issue's own fields hold or, for a customer, a request the drop files.
 * A parent, team or SLA column only shows where an issue sits.
 */
export const MOVABLE_GROUP_FIELDS: ReadonlySet<GroupProperty> = new Set([
  'status',
  'assignee',
  'priority',
  'label',
  'project',
  'milestone',
  'cycle',
  'customer',
]);

/** Whether a board column of this grouping can be dragged into; a label group's always can. */
export const isMovableGroupField = (field: GroupField): boolean =>
  isLabelGroupField(field) || MOVABLE_GROUP_FIELDS.has(field);

/**
 * The fields a list with this context can be grouped or filtered by. A
 * milestone only means something inside one project, so it is left out
 * wherever the context carries no milestones, a customer only where the
 * reader may see customers, and a release only once releases are read.
 */
export const fieldsFor = <T extends string>(
  fields: readonly T[],
  context: Pick<IssueContext, 'milestones' | 'teams' | 'customers' | 'releases'>
): T[] =>
  fields.filter(
    (field) =>
      (field !== 'milestone' || context.milestones !== undefined) &&
      (field !== 'team' || (context.teams ?? []).length > 1) &&
      (field !== 'customer' || context.customers !== undefined) &&
      (field !== 'release' || context.releases !== undefined)
  );

/**
 * The fields a list with this context can be filtered by. Unlike grouping, a
 * milestone filter also works across projects, since its choices are read
 * from each project the list knows.
 */
export const filterFieldsFor = (
  context: Pick<
    IssueContext,
    'milestones' | 'teams' | 'projects' | 'customers' | 'releases'
  >
): FilterField[] =>
  FILTER_FIELDS.filter(
    (field) =>
      (field !== 'milestone' ||
        context.milestones !== undefined ||
        context.projects.length > 0) &&
      (field !== 'team' || (context.teams ?? []).length > 1) &&
      (!CUSTOMER_FILTER_FIELDS.has(field) || context.customers !== undefined) &&
      (field !== 'release' || context.releases !== undefined)
  );

/** How a grouping reads in the interface. */
export const GROUP_LABELS: Record<GroupProperty, string> = {
  status: 'Status',
  assignee: 'Assignee',
  priority: 'Priority',
  label: 'Label',
  milestone: 'Milestone',
  project: 'Project',
  cycle: 'Cycle',
  parent: 'Parent issue',
  team: 'Team',
  sla: 'SLA status',
  customer: 'Customer',
  release: 'Release',
  focus: 'Focus',
  none: 'No grouping',
};

/** The group label a label group grouping names, when the lists hold it. */
export const labelGroupOf = (
  field: LabelGroupField,
  context: Pick<IssueContext, 'labels'>
): ScopedLabel | undefined => {
  const id = field.slice(LABEL_GROUP_PREFIX.length);
  return context.labels.find((label) => label.id === id && isLabelGroup(label));
};

const groupNameKey = (name: string): string => name.trim().toLowerCase();

const memberCache = new WeakMap<
  readonly ScopedLabel[],
  Map<LabelGroupField, ScopedLabel[]>
>();

/**
 * The labels a label group grouping sorts issues by: the group's own labels,
 * and those of like named groups of the other teams a list spans.
 */
export const labelGroupMembers = (
  field: LabelGroupField,
  context: Pick<IssueContext, 'labels'>
): ScopedLabel[] => {
  let cached = memberCache.get(context.labels);
  if (cached === undefined) {
    cached = new Map();
    memberCache.set(context.labels, cached);
  }
  const hit = cached.get(field);
  if (hit !== undefined) return hit;
  const group = labelGroupOf(field, context);
  const name = group === undefined ? undefined : groupNameKey(group.name);
  const members =
    group === undefined
      ? []
      : pickableLabels(context.labels).filter(
          (label) =>
            label.parent_id === group.id ||
            (label.group_name !== undefined &&
              groupNameKey(label.group_name) === name)
        );
  cached.set(field, members);
  return members;
};

/**
 * Whether the label group a grouping names lets this issue carry several of
 * its labels, read from the group in the issue's own team when the list spans
 * teams and from the named group otherwise.
 */
export const groupAllowsMultiple = (
  issue: Pick<IssueRead, 'team_id'>,
  field: LabelGroupField,
  context: Pick<IssueContext, 'labels'>
): boolean => {
  const parents = new Set(
    labelGroupMembers(field, context)
      .filter(
        (label) =>
          label.team_id === undefined || label.team_id === issue.team_id
      )
      .map((label) => label.parent_id)
  );
  const groups = context.labels.filter(
    (label) => isLabelGroup(label) && parents.has(label.id)
  );
  return groups.length === 0
    ? allowsMultiple(labelGroupOf(field, context))
    : groups.some(allowsMultiple);
};

/**
 * The label group groupings a list offers, one per group name, in name order,
 * so like named groups of several teams read as one choice.
 */
export const labelGroupFields = (
  context: Pick<IssueContext, 'labels'>
): LabelGroupField[] => {
  const seen = new Set<string>();
  const fields: LabelGroupField[] = [];
  for (const group of context.labels
    .filter(isLabelGroup)
    .sort((left, right) => left.name.localeCompare(right.name))) {
    const key = groupNameKey(group.name);
    if (seen.has(key)) continue;
    seen.add(key);
    fields.push(labelGroupField(group.id));
  }
  return fields;
};

/**
 * The groupings a list with this context offers, in menu order: each label
 * group follows the plain label grouping, as in Linear.
 */
export const groupFieldsFor = (
  context: Pick<
    IssueContext,
    'milestones' | 'teams' | 'labels' | 'customers' | 'releases'
  >,
  options: { focus?: boolean } = {}
): GroupField[] => {
  const groups = labelGroupFields(context);
  const fields = fieldsFor(GROUP_FIELDS, context).flatMap((field) =>
    field === 'label' ? [field, ...groups] : [field]
  );
  return options.focus === true ? [FOCUS_FIELD, ...fields] : fields;
};

/** How a grouping reads in the interface, a label group by its own name. */
export const groupFieldLabel = (
  field: GroupField,
  context: Pick<IssueContext, 'labels'>
): string =>
  isLabelGroupField(field)
    ? (labelGroupOf(field, context)?.name ?? 'Label group')
    : GROUP_LABELS[field];

/** The orderings a list offers, in menu order. */
export const ORDERINGS: IssueListSort[] = [
  'manual',
  'status_asc',
  'priority_desc',
  'updated_desc',
  'created_desc',
  'completed_desc',
  'start_asc',
  'due_asc',
  'estimate_desc',
  'links_desc',
  'sla_asc',
  'key_asc',
  'customer_requests_desc',
  'customer_important_desc',
  'customer_revenue_desc',
];

/** How an ordering reads in the interface. */
export const ORDERING_LABELS: Record<IssueListSort, string> = {
  manual: 'Manual',
  priority_desc: 'Priority',
  updated_desc: 'Last updated',
  created_desc: 'Created',
  completed_desc: 'Completed',
  due_asc: 'Due date',
  sla_asc: 'SLA breach',
  key_asc: 'Issue ID',
  status_asc: 'Status',
  start_asc: 'Start date',
  estimate_desc: 'Estimate',
  links_desc: 'Link count',
  customer_requests_desc: 'Customer requests',
  customer_important_desc: 'Important customer requests',
  customer_revenue_desc: 'Customer revenue',
};

/** The filterable fields, in menu order. */
export const FILTER_FIELDS: FilterField[] = [
  'status',
  'assignee',
  'creator',
  'subscriber',
  'priority',
  'label',
  'estimate',
  'team',
  'project',
  'milestone',
  'cycle',
  'cycle_added',
  'cycle_added_at',
  'parent',
  'sub_issues',
  'content',
  'created',
  'updated',
  'completed',
  'due',
  'sla',
  'blocked',
  'blocking',
  'relation',
  'customer',
  'customer_status',
  'customer_tier',
  'customer_revenue',
  'customer_size',
  'customer_requests',
  'customer_important',
  'release',
];

/** How a filter field reads in the interface. */
export const FILTER_LABELS: Record<FilterField, string> = {
  status: 'Status',
  assignee: 'Assignee',
  creator: 'Creator',
  subscriber: 'Subscriber',
  priority: 'Priority',
  label: 'Labels',
  estimate: 'Estimate',
  team: 'Team',
  project: 'Project',
  milestone: 'Milestone',
  cycle: 'Cycle',
  cycle_added: 'Added to cycle',
  cycle_added_at: 'Date added to cycle',
  parent: 'Parent issue',
  sub_issues: 'Has sub-issues',
  content: 'Content',
  created: 'Created',
  updated: 'Updated',
  completed: 'Completed',
  due: 'Due date',
  sla: 'SLA',
  blocked: 'Blocked',
  blocking: 'Blocking',
  relation: 'Relations',
  customer: 'Customer',
  customer_status: 'Customer status',
  customer_tier: 'Customer tier',
  customer_revenue: 'Customer revenue',
  customer_size: 'Customer size',
  customer_requests: 'Customer requests',
  customer_important: 'Important request',
  release: 'Release',
};

/**
 * The fields a filter can only keep, never exclude, because the list route
 * takes no `_not` key for them.
 */
export const KEEP_ONLY_FIELDS: ReadonlySet<FilterField> = new Set([
  'sub_issues',
  'sla',
  'blocked',
  'blocking',
  'relation',
  'customer_important',
]);

/**
 * The list query key each filter field maps to. A date field's key is the
 * stem its `_before` and `_after` bounds share, and a number field's the stem
 * its `_min` and `_max` bounds share.
 */
const FILTER_KEYS: Record<FilterField, string> = {
  status: 'status_id',
  assignee: 'assignee_id',
  creator: 'creator_id',
  subscriber: 'subscriber_id',
  priority: 'priority',
  label: 'label_id',
  estimate: 'estimate',
  team: 'team_id_in',
  project: 'project_id',
  milestone: 'project_milestone_id',
  cycle: 'cycle_id',
  cycle_added: 'cycle_added',
  cycle_added_at: 'cycle_added',
  parent: 'parent_id',
  sub_issues: 'has_sub_issues',
  content: 'content',
  created: 'created',
  updated: 'updated',
  completed: 'completed',
  due: 'due',
  sla: 'sla_status',
  blocked: 'is_blocked',
  blocking: 'is_blocking',
  relation: 'has_relation',
  customer: 'customer_id',
  customer_status: 'customer_status_id',
  customer_tier: 'customer_tier_id',
  customer_revenue: 'customer_revenue',
  customer_size: 'customer_size',
  customer_requests: 'customer_request_count',
  customer_important: 'customer_important',
  release: 'release_id',
};

/** The fields whose filter can keep only issues carrying every value. */
export const ALL_OF_FIELDS: ReadonlySet<FilterField> = new Set(['label']);

/** The query key a clause writes, its exclusion or day bound included. */
const clauseKey = (field: FilterField, op: FilterOp): string => {
  if (isDateField(field)) {
    return `${FILTER_KEYS[field]}_${op === 'before' ? 'before' : 'after'}`;
  }
  if (isNumberField(field)) {
    return `${FILTER_KEYS[field]}_${op === 'at_most' ? 'max' : 'min'}`;
  }
  if (op === 'all') {
    return ALL_OF_FIELDS.has(field)
      ? `${FILTER_KEYS[field]}_all`
      : FILTER_KEYS[field];
  }
  if (op !== 'is_not' || KEEP_ONLY_FIELDS.has(field)) return FILTER_KEYS[field];
  return field === 'team' ? 'team_id_not' : `${FILTER_KEYS[field]}_not`;
};

/** The properties a row can show, in the order they are drawn. */
export const DISPLAY_PROPERTIES: ViewVisibleProperty[] = [
  'priority',
  'id',
  'status',
  'sub_issues',
  'labels',
  'pull_requests',
  'project',
  'milestone',
  'cycle',
  'links',
  'estimate',
  'start_date',
  'due_date',
  'sla',
  'customers',
  'customer_revenue',
  'created_at',
  'updated_at',
  'time_in_status',
  'release',
  'assignee',
];

/** How a display property reads in the interface. */
export const PROPERTY_LABELS: Record<ViewVisibleProperty, string> = {
  id: 'ID',
  status: 'Status',
  priority: 'Priority',
  assignee: 'Assignee',
  labels: 'Labels',
  estimate: 'Estimate',
  start_date: 'Start date',
  due_date: 'Due date',
  project: 'Project',
  cycle: 'Cycle',
  parent: 'Parent',
  sub_issues: 'Sub-issues',
  pull_requests: 'Pull requests',
  milestone: 'Milestone',
  links: 'Links',
  created_at: 'Created',
  updated_at: 'Updated',
  time_in_status: 'Time in status',
  release: 'Release',
  sla: 'SLA',
  customers: 'Customers',
  customer_revenue: 'Customer revenue',
};

/** The properties a row shows until someone changes them. */
export const DEFAULT_VISIBLE: ViewVisibleProperty[] = [
  'priority',
  'id',
  'status',
  'sub_issues',
  'labels',
  'pull_requests',
  'project',
  'estimate',
  'due_date',
  'sla',
  'created_at',
  'assignee',
];

/** The state a list opens in with nothing in the URL. */
export const defaultViewState = (layout: ViewLayout = 'list'): ViewState => ({
  filters: [],
  match: 'all',
  groups: [],
  q: '',
  groupBy: 'status',
  subGroupBy: 'none',
  ordering: 'priority_desc',
  reverse: false,
  completedByRecency: false,
  visible: [...DEFAULT_VISIBLE],
  layout,
  showEmpty: layout === 'board',
  showSubIssues: true,
  completed: 'all',
  showArchived: false,
  groupHeader: 'count',
  collapsed: [],
});

const isGroupField = (value: string | null): value is StorableGroupField =>
  value !== null &&
  ((GROUP_FIELDS as string[]).includes(value) || isLabelGroupField(value));

/**
 * Whether the URL may ask for this grouping over `base`. Focus is only read
 * back where the page itself opens on it, so a link carrying it elsewhere
 * keeps the page's own grouping.
 */
const isGroupFieldOver = (
  value: string | null,
  base: ViewState
): value is GroupField =>
  isGroupField(value) ||
  (value === FOCUS_FIELD && base.groupBy === FOCUS_FIELD);

const isOrdering = (value: string | null): value is IssueListSort =>
  value !== null && (ORDERINGS as string[]).includes(value);

const isFilterField = (value: string): value is FilterField =>
  (FILTER_FIELDS as string[]).includes(value);

const isProperty = (value: string): value is ViewVisibleProperty =>
  value in PROPERTY_LABELS;

/** Parses one `f` parameter, `status.is:a,b`, or null when it is malformed. */
const parseClause = (raw: string): FilterClause | null => {
  const colon = raw.indexOf(':');
  if (colon < 0) return null;
  const [field, op] = raw.slice(0, colon).split('.');
  if (field === undefined || !isFilterField(field)) return null;
  const rest = raw.slice(colon + 1);
  const values = isTextField(field)
    ? [rest.trim()].filter((value) => value !== '')
    : rest
        .split(',')
        .map((value) => value.trim())
        .filter((value) => value !== '');
  if (values.length === 0) return null;
  if (isDateField(field)) {
    const day = values[0] ?? '';
    if (!isDayBound(day)) return null;
    return { field, op: op === 'before' ? 'before' : 'after', values: [day] };
  }
  if (isNumberField(field)) {
    const bound = values[0] ?? '';
    if (!isFilterNumber(bound)) return null;
    return {
      field,
      op: op === 'max' ? 'at_most' : 'at_least',
      values: [String(Number(bound))],
    };
  }
  if (op === 'all' && ALL_OF_FIELDS.has(field)) {
    return { field, op: 'all', values };
  }
  return {
    field,
    op: op === 'not' && !KEEP_ONLY_FIELDS.has(field) ? 'is_not' : 'is',
    values,
  };
};

const CLAUSE_OPS: Record<FilterOp, string> = {
  is: 'is',
  is_not: 'not',
  all: 'all',
  before: 'before',
  after: 'after',
  at_least: 'min',
  at_most: 'max',
};

/** Writes one clause as its `f` parameter. */
const writeClause = (clause: FilterClause): string =>
  `${clause.field}.${CLAUSE_OPS[clause.op]}:${clause.values.join(',')}`;

const sameList = (left: readonly string[], right: readonly string[]): boolean =>
  left.length === right.length &&
  left.every((value, index) => value === right[index]);

/** Whether two lists hold the same values, in any order. */
export const sameSet = (
  left: readonly string[],
  right: readonly string[]
): boolean => {
  const held = new Set(left);
  const other = new Set(right);
  return (
    held.size === other.size && [...held].every((value) => other.has(value))
  );
};

const sameFilters = (left: FilterClause[], right: FilterClause[]): boolean =>
  sameList(left.map(writeClause), right.map(writeClause));

/**
 * Writes one group as its `g` parameter: its match, then each clause, every
 * part escaped so a value holding the separator stays whole.
 */
const writeGroup = (group: FilterGroup): string =>
  [group.match, ...group.filters.map(writeClause)]
    .map((part) => encodeURIComponent(part))
    .join(';');

/** Parses one `g` parameter, or null when it is malformed. */
const parseGroup = (raw: string): FilterGroup | null => {
  if (raw === '') return null;
  const [head, ...parts] = raw.split(';').map((part) => {
    try {
      return decodeURIComponent(part);
    } catch {
      return '';
    }
  });
  if (head !== 'all' && head !== 'any') return null;
  return {
    match: head,
    filters: parts
      .map(parseClause)
      .filter((clause): clause is FilterClause => clause !== null),
  };
};

const sameGroups = (left: FilterGroup[], right: FilterGroup[]): boolean =>
  sameList(left.map(writeGroup), right.map(writeGroup));

/** Whether two states draw the same list. */
export const sameViewState = (left: ViewState, right: ViewState): boolean =>
  sameFilters(left.filters, right.filters) &&
  left.match === right.match &&
  sameGroups(left.groups, right.groups) &&
  left.q === right.q &&
  left.groupBy === right.groupBy &&
  left.subGroupBy === right.subGroupBy &&
  left.ordering === right.ordering &&
  left.reverse === right.reverse &&
  left.completedByRecency === right.completedByRecency &&
  sameList(left.visible, right.visible) &&
  left.layout === right.layout &&
  left.showEmpty === right.showEmpty &&
  left.showSubIssues === right.showSubIssues &&
  left.completed === right.completed &&
  left.showArchived === right.showArchived &&
  left.groupHeader === right.groupHeader &&
  sameSet(left.collapsed, right.collapsed);

/**
 * Reads the state out of the URL. Every parameter overrides `base`, and one
 * left out keeps the base value, so a saved view's own settings are the base
 * and only what someone changed on top of it sits in the address.
 */
export const parseViewState = (
  params: URLSearchParams,
  base: ViewState
): ViewState => {
  const filters = params.has('f')
    ? params
        .getAll('f')
        .map(parseClause)
        .filter((clause): clause is FilterClause => clause !== null)
    : base.filters;
  const groups = params.has('g')
    ? params
        .getAll('g')
        .map(parseGroup)
        .filter((group): group is FilterGroup => group !== null)
        .slice(0, MAX_FILTER_GROUPS)
    : base.groups;
  const matchParam = params.get('m');
  const layoutParam = params.get('layout');
  const layout: ViewLayout =
    layoutParam === 'board' || layoutParam === 'list'
      ? layoutParam
      : base.layout;
  const group = params.get('group');
  const sub = params.get('sub');
  const order = params.get('order');
  const rev = params.get('rev');
  const recency = params.get('recency');
  const props = params.get('props');
  const empty = params.get('empty');
  const subs = params.get('subs');
  const done = params.get('done');
  const archived = params.get('archived');
  const head = params.get('head');
  const groupBy = isGroupFieldOver(group, base) ? group : base.groupBy;
  const subGroupBy = isGroupField(sub) ? sub : base.subGroupBy;
  return {
    filters,
    match:
      matchParam === 'any' || matchParam === 'all' ? matchParam : base.match,
    groups,
    q: params.get('q') ?? base.q,
    groupBy,
    subGroupBy: subGroupBy === groupBy ? 'none' : subGroupBy,
    ordering: isOrdering(order) ? order : base.ordering,
    reverse: rev === null ? base.reverse : rev === '1',
    completedByRecency:
      recency === null ? base.completedByRecency : recency === '1',
    visible:
      props === null
        ? base.visible
        : props.split(',').filter((value) => isProperty(value)),
    layout,
    showEmpty:
      empty === null
        ? layout === base.layout
          ? base.showEmpty
          : layout === 'board'
        : empty === '1',
    showSubIssues: subs === null ? base.showSubIssues : subs === '1',
    completed: (done === null ? undefined : parseDone(done)) ?? base.completed,
    showArchived: archived === null ? base.showArchived : archived === '1',
    groupHeader: isGroupHeader(head) ? head : base.groupHeader,
    collapsed: params.has('fold')
      ? [...new Set(params.getAll('fold').filter((key) => key !== ''))]
      : base.collapsed,
  };
};

/**
 * Writes the state into URL parameters, leaving out everything that matches
 * `base`, and keeping any parameter it does not own, such as `view`.
 */
export const writeViewState = (
  state: ViewState,
  base: ViewState,
  keep?: URLSearchParams
): URLSearchParams => {
  const params = new URLSearchParams();
  for (const [key, value] of keep?.entries() ?? []) {
    if (
      ![
        'f',
        'm',
        'g',
        'q',
        'group',
        'sub',
        'order',
        'rev',
        'recency',
        'props',
        'layout',
        'empty',
        'subs',
        'done',
        'archived',
        'head',
        'fold',
      ].includes(key)
    ) {
      params.append(key, value);
    }
  }
  if (!sameFilters(state.filters, base.filters)) {
    if (state.filters.length === 0) params.append('f', '');
    for (const clause of state.filters) params.append('f', writeClause(clause));
  }
  if (state.match !== base.match) params.set('m', state.match);
  if (!sameGroups(state.groups, base.groups)) {
    if (state.groups.length === 0) params.append('g', '');
    for (const group of state.groups) params.append('g', writeGroup(group));
  }
  if (state.q !== base.q) params.set('q', state.q);
  if (state.layout !== base.layout) params.set('layout', state.layout);
  if (state.groupBy !== base.groupBy) params.set('group', state.groupBy);
  if (state.subGroupBy !== base.subGroupBy) params.set('sub', state.subGroupBy);
  if (state.ordering !== base.ordering) params.set('order', state.ordering);
  if (state.reverse !== base.reverse)
    params.set('rev', state.reverse ? '1' : '0');
  if (state.completedByRecency !== base.completedByRecency)
    params.set('recency', state.completedByRecency ? '1' : '0');
  if (!sameList(state.visible, base.visible)) {
    params.set('props', state.visible.join(','));
  }
  const emptyDefault =
    state.layout === base.layout ? base.showEmpty : state.layout === 'board';
  if (state.showEmpty !== emptyDefault) {
    params.set('empty', state.showEmpty ? '1' : '0');
  }
  if (state.showSubIssues !== base.showSubIssues) {
    params.set('subs', state.showSubIssues ? '1' : '0');
  }
  if (state.completed !== base.completed) {
    params.set('done', DONE_PARAMS[state.completed]);
  }
  if (state.showArchived !== base.showArchived) {
    params.set('archived', state.showArchived ? '1' : '0');
  }
  if (state.groupHeader !== base.groupHeader) {
    params.set('head', state.groupHeader);
  }
  if (!sameSet(state.collapsed, base.collapsed)) {
    if (state.collapsed.length === 0) params.append('fold', '');
    for (const key of state.collapsed) params.append('fold', key);
  }
  return params;
};

/** Adds or removes one value on a field's clause, creating the clause. */
export const toggleFilterValue = (
  filters: FilterClause[],
  field: FilterField,
  value: string
): FilterClause[] => {
  const index = filters.findIndex((clause) => clause.field === field);
  const held = filters[index];
  if (held === undefined) {
    return [...filters, { field, op: 'is', values: [value] }];
  }
  const values = held.values.includes(value)
    ? held.values.filter((item) => item !== value)
    : [...held.values, value];
  if (values.length === 0) return filters.filter((_, at) => at !== index);
  return filters.map((clause, at) =>
    at === index ? { ...clause, values } : clause
  );
};

/**
 * The ids a filter on one value stands for. A status or label is matched by
 * name across teams, as the filter bar offers it, so a chip on one team's
 * "Todo" filters every team's "Todo".
 */
export const filterValuesFor = (
  field: FilterField,
  value: string,
  context: Pick<IssueContext, 'statuses' | 'labels'>
): string[] => {
  if (field === 'status') {
    const status = context.statuses.find((item) => item.id === value);
    if (status === undefined) return [value];
    const key = statusGroupKey(status);
    return [
      ...new Set(
        context.statuses
          .filter((item) => statusGroupKey(item) === key)
          .map((item) => item.id)
      ),
    ];
  }
  if (field === 'label') {
    const label = context.labels.find((item) => item.id === value);
    if (label === undefined) return [value];
    const key = labelGroupKey(label);
    return [
      ...new Set(
        context.labels
          .filter((item) => labelGroupKey(item) === key)
          .map((item) => item.id)
      ),
    ];
  }
  return [value];
};

/** The filters with one field narrowed to exactly these values, as a chip click asks. */
export const narrowFilters = (
  filters: FilterClause[],
  field: FilterField,
  values: string[]
): FilterClause[] => [
  ...filters.filter((clause) => clause.field !== field),
  { field, op: 'is', values },
];

/** The values an issue holds for a filter field, `none` standing for unset. */
const issueFilterValues = (issue: IssueRead, field: FilterField): string[] => {
  switch (field) {
    case 'status':
      return [shownStatusId(issue)];
    case 'assignee':
      return [issue.assignee_id ?? NONE];
    case 'creator':
      return [issue.created_by];
    case 'parent':
      return [issue.parent_id ?? NONE];
    case 'sub_issues':
      return [String(issue.progress.total > 0)];
    case 'completed':
      return issue.completed_at === null || issue.completed_at === undefined
        ? []
        : [issue.completed_at.slice(0, 10)];
    case 'team':
      return [issue.team_id];
    case 'priority':
      return [issue.priority];
    case 'label':
      return issue.label_ids.length === 0 ? [NONE] : issue.label_ids;
    case 'created':
      return [issue.created_at.slice(0, 10)];
    case 'updated':
      return [issue.updated_at.slice(0, 10)];
    case 'due':
      return issue.due_date === null ? [] : [issue.due_date.slice(0, 10)];
    case 'estimate':
      return [issue.estimate ?? NONE];
    case 'project':
      return [issue.project_id ?? NONE];
    case 'milestone':
      return [issue.project_milestone_id ?? NONE];
    case 'cycle':
      return [issue.cycle_id ?? NONE];
    case 'cycle_added_at':
      return issue.cycle_id === null ||
        issue.cycle_added_at === null ||
        issue.cycle_added_at === undefined
        ? []
        : [issue.cycle_added_at.slice(0, 10)];
    case 'sla':
      return [liveSlaStatus(issue)];
    case 'blocked':
      return [String((issue.blocked_by_open_count ?? 0) > 0)];
    case 'subscriber':
    case 'cycle_added':
    case 'content':
    case 'blocking':
    case 'relation':
    case 'customer':
    case 'customer_status':
    case 'customer_tier':
    case 'customer_revenue':
    case 'customer_size':
    case 'customer_requests':
    case 'customer_important':
    case 'release':
      return [];
  }
};

/** Whether a clause needs a read the client cannot make, so only the server applies it. */
const decidedByServer = (clause: FilterClause): boolean =>
  SERVER_ONLY_FIELDS.has(clause.field) ||
  (clause.field === 'cycle' &&
    clause.values.some((value) =>
      (RELATIVE_CYCLES as readonly string[]).includes(value)
    ));

/** Whether an issue's title or description holds a piece of text, ignoring case. */
const contentHolds = (issue: IssueRead, text: string): boolean =>
  `${issue.title}\n${issue.body ?? ''}`
    .toLowerCase()
    .includes(text.trim().toLowerCase());

/** The viewer's teams, read from a list's team context, for resolving `my_teams`. */
export const myTeamIds = (
  context: Pick<IssueContext, 'teams'>
): ReadonlySet<string> =>
  new Set(
    (context.teams ?? [])
      .filter((team) => team.isMember === true)
      .map((team) => team.id)
  );

/** A clause with `my_teams` swapped for the viewer's teams, unchanged when it names none. */
export const resolveMyTeams = (
  clause: FilterClause,
  myTeams: ReadonlySet<string>
): FilterClause =>
  clause.field === 'team' && clause.values.includes(MY_TEAMS)
    ? {
        ...clause,
        values: [
          ...new Set([
            ...clause.values.filter((value) => value !== MY_TEAMS),
            ...myTeams,
          ]),
        ],
      }
    : clause;

/**
 * Whether one clause holds for an issue, true for a clause only the server
 * decides. `my_teams` is resolved from `myTeams`, and left to the server when
 * the viewer's teams are not known.
 */
const clauseHolds = (
  issue: IssueRead,
  raw: FilterClause,
  myTeams?: ReadonlySet<string>
): boolean => {
  if (decidedByServer(raw)) return true;
  const named = raw.field === 'team' && raw.values.includes(MY_TEAMS);
  if (named && myTeams === undefined) return true;
  const clause =
    named && myTeams !== undefined ? resolveMyTeams(raw, myTeams) : raw;
  if (isTextField(clause.field)) {
    const hit = contentHolds(issue, clause.values[0] ?? '');
    return clause.op === 'is_not' ? !hit : hit;
  }
  const held = issueFilterValues(issue, clause.field);
  if (clause.op === 'before' || clause.op === 'after') {
    const bound = resolveDayBound(clause.values[0] ?? '', utcToday());
    const day = held[0];
    if (day === undefined) return false;
    return clause.op === 'before' ? day < bound : day > bound;
  }
  if (clause.op === 'all') {
    return clause.values.every((value) => held.includes(value));
  }
  const hit = held.some((value) => clause.values.includes(value));
  return clause.op === 'is' ? hit : !hit;
};

/** Whether a set of conditions holds under its match; an empty `any` set holds. */
const combined = (results: boolean[], match: FilterMatch): boolean =>
  match === 'any'
    ? results.length === 0 || results.some(Boolean)
    : results.every(Boolean);

/**
 * Whether an issue passes the filters, for a list filtered on the client. The
 * top level clauses and each group combine under `match`, every clause by
 * default, and each group combines its own clauses under its own match.
 * `myTeams` is the viewer's teams, which `my_teams` in a team clause names.
 */
export const matchesFilters = (
  issue: IssueRead,
  filters: FilterClause[],
  match: FilterMatch = 'all',
  groups: readonly FilterGroup[] = [],
  myTeams?: ReadonlySet<string>
): boolean =>
  combined(
    [
      ...filters.map((clause) => clauseHolds(issue, clause, myTeams)),
      ...groups.map((group) =>
        combined(
          group.filters.map((clause) => clauseHolds(issue, clause, myTeams)),
          group.match
        )
      ),
    ],
    match
  );

/** The query keys a list of clauses writes, each key's values merged. */
const clauseQuery = (
  filters: readonly FilterClause[]
): Record<string, string | string[]> => {
  const query: Record<string, string | string[]> = {};
  for (const clause of filters) {
    const key = clauseKey(clause.field, clause.op);
    if (
      isDateField(clause.field) ||
      isTextField(clause.field) ||
      isNumberField(clause.field)
    ) {
      const value = clause.values[0];
      if (value !== undefined) query[key] = value;
      continue;
    }
    if (BOOLEAN_FIELDS.has(clause.field)) {
      const [only, ...rest] = [...new Set(clause.values)];
      if (only !== undefined && rest.length === 0) query[key] = only;
      continue;
    }
    const held = query[key];
    const merged = [
      ...(held === undefined ? [] : Array.isArray(held) ? held : [held]),
      ...clause.values,
    ];
    query[key] = [...new Set(merged)];
  }
  return query;
};

/** One stored condition group: its clauses' keys, its match when that is `any`, and any groups inside it. */
export interface SavedFilterGroup {
  [key: string]: string | string[] | SavedFilterGroup[];
}

/** The groups a state sends, each as the keys its clauses write; empty groups drop out. */
export const groupQuery = (
  groups: readonly FilterGroup[]
): SavedFilterGroup[] =>
  groups
    .filter((group) => group.filters.length > 0)
    .map((group) => ({
      ...(group.match === 'any' ? { match: 'any' } : {}),
      ...clauseQuery(group.filters),
    }));

/**
 * The person's own conditions as the server takes them. Every list runs under
 * a fixed scope, such as a team, a project or hiding completed issues, that
 * must always hold, so "match any" never goes on the top of the filter, where
 * it would let an issue in through the scope. The conditions are wrapped in
 * one `any` group instead, the person's groups nested inside it.
 */
const wireConditions = (
  state: Pick<ViewState, 'filters' | 'match' | 'groups'>
): { flat: Record<string, string | string[]>; groups: SavedFilterGroup[] } => {
  const groups = groupQuery(state.groups);
  if (
    state.match === 'all' ||
    (state.filters.length === 0 && groups.length === 0)
  ) {
    return { flat: clauseQuery(state.filters), groups };
  }
  return {
    flat: {},
    groups: [
      {
        match: 'any',
        ...clauseQuery(state.filters),
        ...(groups.length > 0 ? { groups } : {}),
      },
    ],
  };
};

/** The list query a state runs, on top of the fixed scope such as a team. */
export const viewStateQuery = (
  state: ViewState,
  scope: IssueListFilters = {}
): IssueListFilters => {
  const { flat, groups } = wireConditions(state);
  const query: Record<string, string | string[]> = { ...flat };
  if (groups.length > 0) query['groups'] = JSON.stringify(groups);
  return {
    ...scope,
    ...(query as IssueListFilters),
    ...(state.q === '' ? {} : { q: state.q }),
    ...(state.showArchived ? { include_archived: true } : {}),
    sort: state.ordering,
    ...(state.reverse ? { reverse: true } : {}),
    ...(state.completedByRecency ? { completed_by_recency: true } : {}),
  };
};

const asList = (value: string | string[] | undefined): string[] =>
  value === undefined ? [] : Array.isArray(value) ? value : [value];

/** The clauses a stored filter, or one of its groups, holds. */
const filterClauses = (filter: Record<string, unknown>): FilterClause[] => {
  const read = (key: string): string[] => {
    const value = filter[key];
    if (typeof value === 'string') return asList(value);
    if (typeof value === 'number') return [String(value)];
    if (Array.isArray(value)) {
      return value.filter((item): item is string => typeof item === 'string');
    }
    return [];
  };
  const filters: FilterClause[] = [];
  for (const field of FILTER_FIELDS) {
    if (isDateField(field)) {
      for (const op of ['after', 'before'] as const) {
        const day = read(clauseKey(field, op))[0];
        if (day !== undefined && day !== '') {
          filters.push({ field, op, values: [day.slice(0, 10)] });
        }
      }
      continue;
    }
    if (isNumberField(field)) {
      for (const op of ['at_least', 'at_most'] as const) {
        const bound = read(clauseKey(field, op))[0]?.trim();
        if (bound !== undefined && isFilterNumber(bound)) {
          filters.push({ field, op, values: [String(Number(bound))] });
        }
      }
      continue;
    }
    const kept = read(clauseKey(field, 'is'));
    const all = ALL_OF_FIELDS.has(field) ? read(clauseKey(field, 'all')) : [];
    const dropped = KEEP_ONLY_FIELDS.has(field)
      ? []
      : read(clauseKey(field, 'is_not'));
    if (kept.length > 0) filters.push({ field, op: 'is', values: kept });
    if (all.length > 0) filters.push({ field, op: 'all', values: all });
    if (dropped.length > 0) {
      filters.push({ field, op: 'is_not', values: dropped });
    }
  }
  return filters;
};

/** The groups a stored filter carries, as a list or its JSON text; anything else reads as none. */
const parsedGroups = (value: unknown): Record<string, unknown>[] => {
  let raw: unknown = value;
  if (typeof raw === 'string') {
    try {
      raw = JSON.parse(raw);
    } catch {
      return [];
    }
  }
  if (!Array.isArray(raw)) return [];
  return raw.filter(
    (item): item is Record<string, unknown> =>
      typeof item === 'object' && item !== null && !Array.isArray(item)
  );
};

/** The stored groups as the bar edits them, each one level of clauses under its own match. */
const storedGroups = (value: unknown): FilterGroup[] =>
  parsedGroups(value)
    .slice(0, MAX_FILTER_GROUPS)
    .map((item) => ({
      match: item['match'] === 'any' ? 'any' : 'all',
      filters: filterClauses(item),
    }));

/**
 * A stored filter's own conditions as the bar edits them. A filter saved with
 * "match any" holds its conditions in one `any` group, as `wireConditions`
 * writes it, and reads back unwrapped. A filter whose top level says `any`,
 * as an agent may write one, reads as it is.
 */
const storedConditions = (
  filter: Record<string, unknown>
): Pick<ViewState, 'filters' | 'match' | 'groups'> => {
  const filters = filterClauses(filter);
  const raw = parsedGroups(filter['groups']);
  const only = raw.length === 1 ? raw[0] : undefined;
  if (
    filter['match'] !== 'any' &&
    filters.length === 0 &&
    only !== undefined &&
    only['match'] === 'any'
  ) {
    return {
      filters: filterClauses(only),
      match: 'any',
      groups: storedGroups(only['groups']),
    };
  }
  return {
    filters,
    match: filter['match'] === 'any' ? 'any' : 'all',
    groups: storedGroups(raw),
  };
};

/** Reads a saved view back into the state it was saved from. */
export const viewToState = (view: SavedViewDisplayRead): ViewState => {
  const filter = view.filter as Record<string, unknown>;
  const conditions = storedConditions(filter);
  const layout: ViewLayout =
    view.layout === 'board' || view.layout === 'list'
      ? view.layout
      : view.kind === 'board'
        ? 'board'
        : 'list';
  const groupBy: GroupField = view.group_by ?? 'none';
  const sub: GroupField = view.sub_group_by ?? 'none';
  const ordering = view.ordering ?? view.sort;
  return {
    ...conditions,
    q: typeof filter['q'] === 'string' ? filter['q'] : '',
    groupBy,
    subGroupBy: sub === groupBy ? 'none' : sub,
    ordering: isOrdering(ordering) ? ordering : 'priority_desc',
    reverse: view.ordering_reversed === true,
    completedByRecency: view.order_completed_by_recency === true,
    visible: view.visible_properties ?? [...DEFAULT_VISIBLE],
    layout,
    showEmpty: layout === 'board',
    showSubIssues: view.show_sub_issues !== false,
    completed:
      view.completed_window ?? (view.show_completed === false ? 'none' : 'all'),
    showArchived: view.show_archived === true,
    groupHeader: view.group_header === 'estimate' ? 'estimate' : 'count',
    collapsed: [...(view.collapsed_groups ?? [])],
  };
};

/**
 * The stored filter keys a view carries that the filter bar does not edit:
 * its team, a status category and the issues a one-off key list saved. They are the fixed scope the view runs
 * under, kept as they are when the view is updated.
 */
const SCOPE_KEYS = [
  'team_id',
  'status_category',
  'status_category_not',
  'issue_id',
] as const;

/** The fixed scope of a stored filter, as the list query it adds. */
export const viewScope = (filter: SavedViewFilter): IssueListFilters => {
  const query = viewFilterToQuery(filter) as Record<string, unknown>;
  const scope: Record<string, unknown> = {};
  for (const key of SCOPE_KEYS) {
    if (query[key] !== undefined) scope[key] = query[key];
  }
  return scope;
};

/** The stored filter a state saves as, on top of the scope it runs under. */
export const stateToViewFilter = (
  state: ViewState,
  scope: IssueListFilters = {}
): SavedViewFilter => {
  const query = viewStateQuery(state, scope) as Record<string, unknown>;
  const filter: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(query)) {
    if (
      key !== 'sort' &&
      key !== 'reverse' &&
      key !== 'completed_by_recency' &&
      key !== 'cursor' &&
      key !== 'limit' &&
      key !== 'include_archived' &&
      key !== 'archived_only' &&
      key !== 'include_sub_teams' &&
      key !== 'groups'
    )
      filter[key] = value;
  }
  const { groups } = wireConditions(state);
  if (groups.length > 0) filter['groups'] = groups;
  return filter;
};

/**
 * The grouping a saved view or team default stores for a field, null for
 * none. Focus has no stored form, so it stores as none; every save path
 * refuses a Focus state through `usesFocusGrouping` before it gets here.
 */
export const storedGrouping = (field: GroupField): ViewGroupBy | null =>
  field === 'none' || field === FOCUS_FIELD ? null : field;

/** The display settings a state saves as. */
export const stateToViewDisplay = (
  state: ViewState
): Pick<
  SavedViewDisplayCreate,
  | 'sort'
  | 'ordering'
  | 'ordering_reversed'
  | 'order_completed_by_recency'
  | 'group_by'
  | 'sub_group_by'
  | 'visible_properties'
  | 'layout'
  | 'show_sub_issues'
  | 'show_completed'
  | 'completed_window'
  | 'show_archived'
  | 'group_header'
  | 'collapsed_groups'
> => ({
  sort: state.ordering,
  ordering: state.ordering,
  ordering_reversed: state.reverse,
  order_completed_by_recency: state.completedByRecency,
  group_by: storedGrouping(state.groupBy),
  sub_group_by:
    state.subGroupBy === state.groupBy
      ? null
      : storedGrouping(state.subGroupBy),
  visible_properties: state.visible,
  layout: state.layout,
  show_sub_issues: state.showSubIssues,
  show_completed: state.completed !== 'none',
  completed_window: state.completed,
  show_archived: state.showArchived,
  group_header: state.groupHeader,
  collapsed_groups: [...state.collapsed],
});

/** How a new view is filed and how it looks, beyond its filters and display. */
export interface ViewBodyOptions {
  /** True with no `shareWith` to share the view with the whole workspace. */
  shared?: boolean;
  look?: SavedViewLook;
}

/**
 * The saved view body a state creates. `shareWith` makes it a team view that
 * everyone in that team sees; `shared` with no team makes it a workspace
 * view; with neither the view is the caller's own.
 */
export const stateToViewBody = (
  state: ViewState,
  name: string,
  scope: IssueListFilters = {},
  shareWith?: string,
  options: ViewBodyOptions = {}
): SavedViewDisplayCreate => ({
  name,
  kind: state.layout,
  filter: stateToViewFilter(state, scope),
  ...stateToViewDisplay(state),
  ...(shareWith === undefined ? {} : { team_id: shareWith }),
  ...(shareWith === undefined && options.shared === true
    ? { shared: true }
    : {}),
  ...(options.look ?? {}),
});

/**
 * The key statuses are grouped under, shared by like named statuses across
 * teams. The synthetic Triage status has a key of its own, apart from any real
 * status a team happens to name Triage.
 */
export const statusGroupKey = (status: StatusRead): string =>
  status.id === TRIAGE_STATUS_ID
    ? TRIAGE_GROUP_KEY
    : `${status.category}:${status.name.trim().toLowerCase()}`;

/**
 * Orders statuses by group key, which settles groups at one position the way
 * the server pages them, whatever order the teams were read in.
 *
 * @param left - One status.
 * @param right - The other.
 * @returns Below zero, zero or above zero, as a sort takes it.
 */
const byStatusGroupKey = (left: StatusRead, right: StatusRead): number => {
  const [a, b] = [statusGroupKey(left), statusGroupKey(right)];
  return a === b ? 0 : a < b ? -1 : 1;
};

/** The key labels are grouped under, shared by like named labels across teams, and by their group's name. */
export const labelGroupKey = (label: ScopedLabel): string =>
  (label.group_name === undefined
    ? label.name
    : `${label.group_name}/${label.name}`
  )
    .trim()
    .toLowerCase();

/** How a label reads in a merged list: `Group/Label` inside a group. */
export const scopedLabelName = (label: ScopedLabel): string =>
  label.group_name === undefined
    ? label.name
    : `${label.group_name}/${label.name}`;

/** One group of rows and how its header reads. */
export interface IssueGroup {
  key: string;
  field: GroupField;
  label: string;
  /** The status category, for a status group's glyph. */
  category?: StatusCategory;
  /** The first status's resolved icon, color and fill, for its glyph. */
  statusLook?: StatusLook;
  /** The priority, for a priority group's glyph. */
  priority?: IssuePriority;
  /** The label colour, for a label group's dot. */
  color?: string;
  /** The person's name, for an assignee group's avatar. */
  person?: string;
  /** The milestone's rolled up progress as a whole percent, for its header. */
  progress?: number;
  /** The milestone itself, for a milestone group's progress glyph. */
  milestone?: MilestoneRead;
  /** How many requests the customer has made, for a customer group's header. */
  requests?: number;
  issues: OrderedIssueRead[];
}

/**
 * Whether a closed issue falls inside a completed window. A bounded window
 * measures from when the issue was completed, or from its last change when it
 * was canceled or closed before that was stamped.
 */
const insideWindow = (
  issue: OrderedIssueRead,
  window: CompletedWindow,
  now: number
): boolean => {
  if (window === 'all') return true;
  const days = WINDOW_DAYS[window];
  if (days === undefined) return false;
  const closed = Date.parse(issue.completed_at ?? issue.updated_at);
  if (Number.isNaN(closed)) return true;
  return now - closed <= days * 24 * 60 * 60 * 1000;
};

/**
 * The issues a state shows out of what the query returned: sub-issues drop
 * out when the display options hide them, and closed issues outside the
 * completed window do too.
 */
export const shownIssues = <T extends OrderedIssueRead>(
  issues: T[],
  state: Pick<ViewState, 'showSubIssues' | 'completed'>,
  context: IssueContext,
  now: number = Date.now()
): T[] => {
  if (state.showSubIssues && state.completed === 'all') return issues;
  return issues.filter((issue) => {
    if (!state.showSubIssues && issue.parent_id !== null) return false;
    if (state.completed !== 'all') {
      const category = statusOf(issue, context)?.category;
      if (
        (category === 'completed' || category === 'cancelled') &&
        !insideWindow(issue, state.completed, now)
      )
        return false;
    }
    return true;
  });
};

/** The folded-set key that hides a board column. */
export const hiddenColumnKey = (column: string): string => `column/${column}`;

/**
 * The folded-set key that hides a list sub-group inside its parent group. It
 * shares the board column prefix, so the hidden state lives in the same set
 * and saves with the view the same way.
 */
export const hiddenSubGroupKey = (group: string, sub: string): string =>
  hiddenColumnKey(`${group}/${sub}`);

/** A group hidden from a list, with the parent it sits in when it is a sub-group. */
export interface HiddenGroup {
  /** The folded-set key that hides the group. */
  key: string;
  group: IssueGroup;
  parent?: IssueGroup | undefined;
}

/**
 * Splits a list's sections into the ones it shows, with their hidden
 * sub-groups dropped, and the groups hidden from it. A grouping of none has
 * no header to hide, so its one section always shows.
 */
export const splitHiddenSections = <
  S extends { group: IssueGroup; subs: IssueGroup[] | null },
>(
  sections: readonly S[],
  collapsed: ReadonlySet<string>
): { shown: S[]; hidden: HiddenGroup[] } => {
  const shown: S[] = [];
  const hidden: HiddenGroup[] = [];
  for (const section of sections) {
    const { group, subs } = section;
    const key = hiddenColumnKey(group.key);
    if (group.field !== 'none' && collapsed.has(key)) {
      hidden.push({ key, group });
      continue;
    }
    if (subs === null) {
      shown.push(section);
      continue;
    }
    const kept: IssueGroup[] = [];
    for (const sub of subs) {
      const subKey = hiddenSubGroupKey(group.key, sub.key);
      if (collapsed.has(subKey))
        hidden.push({ key: subKey, group: sub, parent: group });
      else kept.push(sub);
    }
    shown.push(
      kept.length === subs.length ? section : { ...section, subs: kept }
    );
  }
  return { shown, hidden };
};

/** The ids an issue is resolved by: its own team and the rows it points at. */
export type IssueRefs = Pick<
  OrderedIssueRead,
  'team_id' | 'status_id' | 'label_ids' | 'in_triage'
>;

/**
 * One lookup keyed by row id, holding the issue's own team copy of a row that
 * several teams list, or the first copy when its team lists none.
 */
const lookupFor = <T extends { id: string; team_id?: string }>(
  rows: readonly T[],
  teamId: string
): Map<string, T> => {
  const byId = new Map<string, T>();
  for (const row of rows) {
    const held = byId.get(row.id);
    if (
      held === undefined ||
      (held.team_id !== teamId && row.team_id === teamId)
    ) {
      byId.set(row.id, row);
    }
  }
  return byId;
};

/**
 * The status an issue shows under, from a list that may span teams. A workspace
 * status appears once per team in such a list, and the issue's own team copy
 * carries that team's name for it. An issue waiting in triage shows under the
 * synthetic Triage status, its real one hidden.
 */
export const statusForIssue = <T extends ScopedStatus>(
  issue: IssueRefs,
  statuses: readonly T[]
): T | ScopedStatus | undefined =>
  issue.in_triage === true
    ? triageStatusFor(issue.team_id)
    : lookupFor(statuses, issue.team_id).get(issue.status_id);

/**
 * The labels an issue carries, each id once, in the order the lists name
 * them. A workspace label every team inherits is one id listed per team, and
 * resolves to the issue's own team copy, so a team override reads as that
 * team names it.
 */
export const labelsForIssue = <T extends ScopedLabel>(
  issue: IssueRefs,
  labels: readonly T[]
): T[] => {
  const carried = new Set(issue.label_ids);
  return [...lookupFor(labels, issue.team_id).values()].filter((label) =>
    carried.has(label.id)
  );
};

/** The status an issue sits in, resolved against its own team when known. */
export const statusOf = (
  issue: OrderedIssueRead,
  context: IssueContext
): ScopedStatus | undefined => statusForIssue(issue, context.statuses);

/** The labels an issue carries, each once, as its own team names them. */
export const labelsOf = (
  issue: OrderedIssueRead,
  context: IssueContext
): ScopedLabel[] => labelsForIssue(issue, context.labels);

/**
 * The milestone an issue sits under, or undefined when it has none. A
 * milestone deleted a moment ago can still be on the issue until the server
 * clears it, and reads as none rather than as a stage that is gone.
 */
export const milestoneOf = (
  issue: OrderedIssueRead,
  context: IssueContext
): MilestoneRead | undefined => {
  const id = issue.project_milestone_id ?? null;
  if (id === null) return undefined;
  return context.milestones?.find(
    (milestone) =>
      milestone.milestone_id === id && milestone.project_id === issue.project_id
  );
};

const currentCycleCache = new WeakMap<
  readonly CycleRead[],
  ReadonlySet<string>
>();

/** The current cycles of the teams a list spans, worked out once per cycle list. */
const currentCyclesOf = (context: IssueContext): ReadonlySet<string> => {
  let ids = currentCycleCache.get(context.cycles);
  if (ids === undefined) {
    ids = currentCycleIds(context.cycles);
    currentCycleCache.set(context.cycles, ids);
  }
  return ids;
};

/** The Focus section an issue lands in, from its status as the lists resolve it. */
export const focusKeyOf = (
  issue: OrderedIssueRead,
  context: IssueContext
): string =>
  focusSectionOf(
    issue,
    statusOf(issue, context)?.category,
    currentCyclesOf(context)
  );

/** The group keys one issue falls under. A label group may hold it several times. */
export const groupKeysOf = (
  issue: OrderedIssueRead,
  field: GroupField,
  context: IssueContext
): string[] => {
  switch (field) {
    case 'status': {
      const status = statusOf(issue, context);
      return [status === undefined ? NONE : statusGroupKey(status)];
    }
    case 'assignee':
      return [issue.assignee_id ?? NONE];
    case 'priority':
      return [issue.priority];
    case 'label': {
      const keys = [...new Set(labelsOf(issue, context).map(labelGroupKey))];
      return keys.length === 0 ? [NONE] : keys;
    }
    case 'milestone':
      return [milestoneOf(issue, context)?.milestone_id ?? NONE];
    case 'project':
      return [issue.project_id ?? NONE];
    case 'cycle':
      return [issue.cycle_id ?? NONE];
    case 'parent':
      return [issue.parent_id ?? NONE];
    case 'team':
      return [issue.team_id];
    case 'sla':
      return [liveSlaStatus(issue)];
    case FOCUS_FIELD:
      return [focusKeyOf(issue, context)];
    case 'customer': {
      const keys = [...new Set(context.customerRequests?.get(issue.id) ?? [])];
      return keys.length === 0 ? [NONE] : keys;
    }
    case 'release': {
      const keys = [...new Set(context.issueReleases?.get(issue.id) ?? [])];
      return keys.length === 0 ? [NONE] : keys;
    }
    default: {
      if (!isLabelGroupField(field)) return ['all'];
      const members = new Set(
        labelGroupMembers(field, context).map((label) => label.id)
      );
      const held = labelsOf(issue, context).filter((label) =>
        members.has(label.id)
      );
      const [first] = held;
      if (first === undefined) return [NONE];
      return groupAllowsMultiple(issue, field, context)
        ? [...new Set(held.map(labelGroupKey))]
        : [labelGroupKey(first)];
    }
  }
};

/** The SLA statuses in the order a grouping reads them: the most urgent first. */
export const SLA_GROUP_ORDER: readonly SlaStatus[] = [
  'breached',
  'at_risk',
  'on_track',
  'none',
];

/** The glyph each Focus section heads with: a priority, a status category or triage. */
const FOCUS_GLYPHS: Partial<
  Record<FocusSection, Pick<IssueGroup, 'priority' | 'category' | 'statusLook'>>
> = {
  urgent: { priority: 'urgent' },
  active: { category: 'started' },
  triage: { category: 'backlog', statusLook: TRIAGE_LOOK },
  backlog: { category: 'backlog' },
  completed: { category: 'completed' },
};

const CLOSED_PROJECT_STATUSES: ReadonlySet<string> = new Set([
  'completed',
  'canceled',
]);

const spansTeams = (context: IssueContext): boolean =>
  (context.teams?.length ?? 0) > 1;

/** How a cycle heads its group, led by its team's key when a list spans teams. */
const cycleLabel = (cycle: CycleRead, context: IssueContext): string => {
  if (!spansTeams(context)) return cycle.name;
  const team = context.teams?.find((entry) => entry.id === cycle.team_id);
  const prefix = team?.key ?? team?.name;
  return prefix === undefined ? cycle.name : `${prefix} ${cycle.name}`;
};

/** How a parent issue heads its group: its key and title. */
const parentLabel = (parent: ParentRef): string =>
  `${parent.key} ${parent.title}`;

/** The releases carrying an issue, the newest first, from the release index. */
export const releasesOf = (
  issue: Pick<IssueRead, 'id'>,
  context: Pick<IssueContext, 'releases' | 'issueReleases'>
): IssueRelease[] => {
  const ids = context.issueReleases?.get(issue.id) ?? [];
  if (ids.length === 0) return [];
  return (context.releases ?? [])
    .filter((release) => ids.includes(release.id))
    .sort(
      (left, right) =>
        right.createdAt.localeCompare(left.createdAt) ||
        right.id.localeCompare(left.id)
    );
};

/** The display properties that read the customers who asked for each issue. */
export const CUSTOMER_PROPERTIES: readonly ViewVisibleProperty[] = [
  'customers',
  'customer_revenue',
];

/** Whether a row shows a property that needs each issue's customer requests. */
export const showsCustomerProperties = (
  visible: readonly ViewVisibleProperty[]
): boolean =>
  CUSTOMER_PROPERTIES.some((property) => visible.includes(property));

/**
 * The customers that asked for an issue, highest revenue first and then by
 * name. Empty where the reader may not see customers or no request names it.
 */
export const customersOf = (
  issue: Pick<IssueRead, 'id'>,
  context: Pick<IssueContext, 'customers' | 'customerRequests'>
): IssueCustomer[] => {
  const all = context.customers;
  if (all === undefined) return [];
  const ids = context.customerRequests?.get(issue.id) ?? [];
  if (ids.length === 0) return [];
  return all
    .filter((customer) => ids.includes(customer.id))
    .sort(
      (left, right) =>
        (right.revenue ?? 0) - (left.revenue ?? 0) ||
        left.name.localeCompare(right.name)
    );
};

/** The summed revenue of the customers that asked for an issue, 0 for none. */
export const customerRevenueOf = (
  issue: Pick<IssueRead, 'id'>,
  context: Pick<IssueContext, 'customers' | 'customerRequests'>
): number =>
  customersOf(issue, context).reduce(
    (sum, customer) => sum + (customer.revenue ?? 0),
    0
  );

/**
 * Releases in the order their groups read: by how far down the pipeline each
 * got, those that reached no stage first, then the newest first.
 */
export const releasesInOrder = (
  releases: readonly IssueRelease[]
): IssueRelease[] =>
  [...releases].sort(
    (left, right) =>
      left.stagePosition - right.stagePosition ||
      right.createdAt.localeCompare(left.createdAt) ||
      right.id.localeCompare(left.id)
  );

/**
 * The header a row's group takes when the field's shells do not hold it, such
 * as a closed project, a finished cycle or a parent outside the list.
 */
const fallbackLabel = (
  field: GroupField,
  key: string,
  context: IssueContext
): string => {
  switch (field) {
    case 'assignee':
      return 'Unknown person';
    case 'status':
      return 'Unknown status';
    case 'project':
      return (
        context.projects.find((project) => project.project_id === key)?.name ??
        'Unknown project'
      );
    case 'cycle': {
      const cycle = context.cycles.find((entry) => entry.cycle_id === key);
      return cycle === undefined ? 'Unknown cycle' : cycleLabel(cycle, context);
    }
    case 'parent': {
      const parent = context.parents?.get(key);
      return parent === undefined ? 'Unknown parent' : parentLabel(parent);
    }
    case 'team':
      return (
        context.teams?.find((team) => team.id === key)?.name ?? 'Unknown team'
      );
    case 'customer':
      return 'Unknown customer';
    case 'release':
      return (
        context.releases?.find((release) => release.id === key)?.name ??
        'Unknown release'
      );
    default:
      return key;
  }
};

/**
 * The groups of a label group grouping: No <group> first, then one per label
 * of the group in name order, like named labels of several teams sharing one.
 */
const labelGroupShells = (
  field: LabelGroupField,
  context: IssueContext
): Omit<IssueGroup, 'issues'>[] => {
  const shells: Omit<IssueGroup, 'issues'>[] = [
    { key: NONE, field, label: `No ${groupFieldLabel(field, context)}` },
  ];
  const seen = new Set<string>();
  for (const label of [...labelGroupMembers(field, context)].sort(
    (left, right) => left.name.localeCompare(right.name)
  )) {
    const key = labelGroupKey(label);
    if (seen.has(key)) continue;
    seen.add(key);
    shells.push({ key, field, label: label.name, color: label.color });
  }
  return shells;
};

/** Every group a field can have, in display order, before rows are placed. */
const groupShells = (
  field: GroupField,
  context: IssueContext
): Omit<IssueGroup, 'issues'>[] => {
  switch (field) {
    case 'status': {
      const seen = new Set<string>();
      const shells: Omit<IssueGroup, 'issues'>[] = [];
      const ordered = [...context.statuses].sort(
        (left, right) =>
          STATUS_CATEGORY_ORDER.indexOf(left.category) -
            STATUS_CATEGORY_ORDER.indexOf(right.category) ||
          left.position - right.position ||
          byStatusGroupKey(left, right)
      );
      for (const status of ordered) {
        const key = statusGroupKey(status);
        if (seen.has(key)) continue;
        seen.add(key);
        shells.push({
          key,
          field,
          label: status.name,
          category: status.category,
          statusLook: statusLook(status, context.statuses),
        });
      }
      return shells;
    }
    case 'assignee': {
      const me = context.people.find(
        (person) => person.user_id === context.currentUserId
      );
      const others = context.people
        .filter((person) => person !== me)
        .sort((left, right) =>
          personLabel(left).localeCompare(personLabel(right))
        );
      return [
        { key: NONE, field, label: 'No assignee' },
        ...(me === undefined ? [] : [me]).concat(others).map((person) => ({
          key: person.user_id,
          field,
          label: personLabel(person),
          person: personLabel(person),
        })),
      ];
    }
    case 'priority':
      return PRIORITIES.map((priority) => ({
        key: priority,
        field,
        label: PRIORITY_LABELS[priority],
        priority,
      }));
    case 'label': {
      const seen = new Set<string>();
      const shells: Omit<IssueGroup, 'issues'>[] = [
        { key: NONE, field, label: 'No label' },
      ];
      for (const label of pickableLabels(context.labels).sort((left, right) =>
        scopedLabelName(left).localeCompare(scopedLabelName(right))
      )) {
        const key = labelGroupKey(label);
        if (seen.has(key)) continue;
        seen.add(key);
        shells.push({
          key,
          field,
          label: scopedLabelName(label),
          color: label.color,
        });
      }
      return shells;
    }
    case 'milestone':
      return [
        ...[...(context.milestones ?? [])]
          .sort((left, right) =>
            left.sort_order < right.sort_order
              ? -1
              : left.sort_order > right.sort_order
                ? 1
                : 0
          )
          .map((milestone) => ({
            key: milestone.milestone_id,
            field,
            label: milestone.name,
            progress: progressPercent(milestone),
            milestone,
          })),
        { key: NONE, field, label: 'No milestone' },
      ];
    case 'project':
      return [
        ...context.projects
          .filter((project) => !CLOSED_PROJECT_STATUSES.has(project.status))
          .sort((left, right) => left.name.localeCompare(right.name))
          .map((project) => ({
            key: project.project_id,
            field,
            label: project.name,
            progress: progressPercent(project),
          })),
        { key: NONE, field, label: 'No project' },
      ];
    case 'cycle':
      return [
        ...context.cycles
          .filter(
            (cycle) =>
              !cycle.cancelled &&
              cycle.status !== 'cancelled' &&
              cycle.status !== 'completed'
          )
          .sort(
            (left, right) =>
              left.start_date.localeCompare(right.start_date) ||
              cycleLabel(left, context).localeCompare(
                cycleLabel(right, context)
              )
          )
          .map((cycle) => ({
            key: cycle.cycle_id,
            field,
            label: cycleLabel(cycle, context),
            progress: completionPercent(cycle.counts),
          })),
        { key: NONE, field, label: 'No cycle' },
      ];
    case 'parent':
      return [{ key: NONE, field, label: 'No parent' }];
    case 'team':
      return (context.teams ?? []).map((team) => ({
        key: team.id,
        field,
        label: team.name,
      }));
    case 'sla':
      return SLA_GROUP_ORDER.map((status) => ({
        key: status,
        field,
        label: SLA_STATUS_LABELS[status],
      }));
    case FOCUS_FIELD:
      return FOCUS_SECTIONS.map((section) => ({
        key: section,
        field,
        label: FOCUS_SECTION_LABELS[section],
        ...FOCUS_GLYPHS[section],
      }));
    case 'customer':
      return [
        ...[...(context.customers ?? [])]
          .sort(
            (left, right) =>
              (right.revenue ?? 0) - (left.revenue ?? 0) ||
              left.name.localeCompare(right.name)
          )
          .map((customer) => ({
            key: customer.id,
            field,
            label: customer.name,
            ...(customer.requestCount === undefined
              ? {}
              : { requests: customer.requestCount }),
          })),
        { key: NONE, field, label: 'No customer' },
      ];
    case 'release':
      return [
        ...releasesInOrder(context.releases ?? []).map((release) => ({
          key: release.id,
          field,
          label: release.name,
        })),
        { key: NONE, field, label: 'No release' },
      ];
    default:
      return isLabelGroupField(field)
        ? labelGroupShells(field, context)
        : [{ key: 'all', field, label: 'All issues' }];
  }
};

/**
 * Splits rows into groups in display order. Rows keep their order inside a
 * group. A group with no rows is kept only when `showEmpty` is set, and a
 * row whose value is missing from the lists, such as someone who has left
 * the team, gets a group of its own rather than disappearing. Issues waiting
 * in triage lead a status grouping under a Triage group of their own. Focus
 * sections never show empty, and order their rows started first, then by
 * priority, the incoming order breaking ties.
 */
export const groupIssues = (
  issues: OrderedIssueRead[],
  field: GroupField,
  context: IssueContext,
  showEmpty: boolean
): IssueGroup[] => {
  const groups = groupShells(field, context).map((shell) => ({
    ...shell,
    issues: [] as OrderedIssueRead[],
  }));
  const byKey = new Map(groups.map((group) => [group.key, group]));
  for (const issue of issues) {
    for (const key of groupKeysOf(issue, field, context)) {
      let group = byKey.get(key);
      if (
        group === undefined &&
        field === 'status' &&
        key === TRIAGE_GROUP_KEY
      ) {
        group = {
          key,
          field,
          label: TRIAGE_STATUS_NAME,
          category: 'backlog',
          statusLook: TRIAGE_LOOK,
          issues: [],
        };
        byKey.set(key, group);
        groups.unshift(group);
      }
      if (group === undefined) {
        group = {
          key,
          field,
          label: fallbackLabel(field, key, context),
          ...(field === 'assignee' ? { person: '?' } : {}),
          issues: [],
        };
        byKey.set(key, group);
        groups.push(group);
      }
      group.issues.push(issue);
    }
  }
  if (field === 'parent') {
    const index = groups.findIndex((group) => group.key === NONE);
    if (index !== -1) groups.push(...groups.splice(index, 1));
  }
  if (field === FOCUS_FIELD) {
    return groups
      .filter((group) => group.issues.length > 0)
      .map((group) => ({
        ...group,
        issues: orderWithinFocus(
          group.issues,
          (issue) => statusOf(issue, context)?.category
        ),
      }));
  }
  return showEmpty || field === 'none'
    ? groups
    : groups.filter((group) => group.issues.length > 0);
};

/**
 * The groups left once status groups outside a set of categories are dropped,
 * so a view scoped to some categories never shows columns the scope cannot
 * fill. Groups of any other field, or any set left out, pass through.
 */
export const withinStatusCategories = (
  groups: IssueGroup[],
  field: GroupField,
  categories: readonly StatusCategory[] | undefined
): IssueGroup[] =>
  categories === undefined || field !== 'status'
    ? groups
    : groups.filter(
        (group) =>
          group.category === undefined || categories.includes(group.category)
      );

/**
 * When an issue's SLA breaches, in milliseconds, or null when it has no
 * timer, so the SLA ordering can put those last. A paused timer sorts by the
 * deadline it would have if it resumed now.
 */
const slaDeadline = (issue: OrderedIssueRead): number | null => {
  if (issue.sla_status === 'none' || !issue.sla_breaches_at) return null;
  return slaEffectiveDeadline(issue);
};

const PRIORITY_RANK: Record<IssuePriority, number> = {
  urgent: 0,
  high: 1,
  medium: 2,
  low: 3,
  none: 4,
};

const TSHIRT_POINTS: Record<string, number> = {
  XS: 1,
  S: 2,
  M: 3,
  L: 5,
  XL: 8,
  XXL: 13,
  XXXL: 21,
};

/**
 * An estimate as whole points, the way the server weighs it: a t-shirt size
 * on its ladder, a number as itself, anything else as zero.
 */
export const estimatePoints = (estimate: string | null): number => {
  if (estimate === null) return 0;
  const text = estimate.trim();
  const size = TSHIRT_POINTS[text.toUpperCase()];
  if (size !== undefined) return size;
  const number = Number(text);
  return Number.isFinite(number) && number > 0 ? Math.trunc(number) : 0;
};

const isUnestimated = (estimate: string | null): boolean =>
  estimate === null || estimate.trim() === '';

/**
 * Where an issue's status sits on its board: triage first, then category and
 * position, and a status missing from the lists last.
 */
const statusRank = (
  issue: OrderedIssueRead,
  context: IssueContext | undefined
): [number, number] => {
  if (issue.in_triage === true) return [-1, 0];
  const status =
    context === undefined
      ? undefined
      : context.statuses.find(
          (entry) =>
            entry.id === issue.status_id &&
            (entry.team_id === undefined || entry.team_id === issue.team_id)
        );
  if (status === undefined) return [STATUS_CATEGORY_ORDER.length, 0];
  const category = STATUS_CATEGORY_ORDER.indexOf(status.category);
  return [
    category === -1 ? STATUS_CATEGORY_ORDER.length : category,
    status.position,
  ];
};

/** Whether an issue lacks the value an ordering reads, so it sorts last either way. */
const lacksValue = (
  issue: OrderedIssueRead,
  ordering: IssueListSort,
  rank?: ReadonlyMap<string, number>
): boolean => {
  switch (ordering) {
    case 'manual':
      return rank === undefined
        ? (issue.sort_order ?? null) === null
        : !rank.has(issue.id);
    case 'due_asc':
      return issue.due_date === null;
    case 'sla_asc':
      return slaDeadline(issue) === null;
    case 'start_asc':
      return (issue.start_date ?? null) === null;
    case 'estimate_desc':
      return isUnestimated(issue.estimate);
    case 'completed_desc':
      return (issue.completed_at ?? null) === null;
    default:
      return false;
  }
};

/** Options for ordering rows beyond the ordering itself. */
export interface SortOptions {
  /** Read the ordering backwards, rows lacking its value still last. */
  reverse?: boolean;
  /** The statuses the status ordering ranks rows by. */
  context?: IssueContext;
  /**
   * Positions by issue id that the manual ordering follows in place of each
   * issue's sort order, such as the order a one-off key list names them in.
   */
  rank?: ReadonlyMap<string, number> | undefined;
  /**
   * Move completed and canceled rows after the open ones, newest closed
   * first, as the list route's `completed_by_recency` does.
   */
  completedByRecency?: boolean;
}

/** When an issue was completed or canceled, or null while it is open. */
const closedAt = (issue: OrderedIssueRead): string | null =>
  issue.completed_at ?? issue.cancelled_at ?? null;

/**
 * Orders rows the way the list route does, so an optimistic change lands in
 * its new place at once rather than on the next read. Priority ties go
 * to the newest created, then the higher id; status ties go to the higher
 * priority; other ties keep their incoming order. Reversing flips the
 * comparison but keeps rows lacking the sorted value last, as the server does.
 * Ordering completed by recency puts closed rows after the open ones, newest
 * closed first, whatever the ordering or its direction.
 */
export const sortIssues = (
  issues: OrderedIssueRead[],
  ordering: IssueListSort,
  options: SortOptions = {}
): OrderedIssueRead[] => {
  const direction = options.reverse === true ? -1 : 1;
  const indexed = issues.map((issue, index) => ({ issue, index }));
  const compare = (left: OrderedIssueRead, right: OrderedIssueRead): number => {
    switch (ordering) {
      case 'manual': {
        if (options.rank !== undefined)
          return (
            (options.rank.get(left.id) ?? 0) - (options.rank.get(right.id) ?? 0)
          );
        const a = left.sort_order ?? '';
        const b = right.sort_order ?? '';
        return a < b ? -1 : a > b ? 1 : 0;
      }
      case 'priority_desc':
        return (
          PRIORITY_RANK[left.priority] - PRIORITY_RANK[right.priority] ||
          right.created_at.localeCompare(left.created_at) ||
          right.id.localeCompare(left.id)
        );
      case 'updated_desc':
        return right.updated_at.localeCompare(left.updated_at);
      case 'created_desc':
        return right.created_at.localeCompare(left.created_at);
      case 'completed_desc':
        return (
          (right.completed_at ?? '').localeCompare(left.completed_at ?? '') ||
          right.id.localeCompare(left.id)
        );
      case 'due_asc':
        return (left.due_date ?? '').localeCompare(right.due_date ?? '');
      case 'sla_asc':
        return (slaDeadline(left) ?? 0) - (slaDeadline(right) ?? 0);
      case 'start_asc':
        return (left.start_date ?? '').localeCompare(right.start_date ?? '');
      case 'estimate_desc':
        return (
          estimatePoints(right.estimate) - estimatePoints(left.estimate) ||
          right.id.localeCompare(left.id)
        );
      case 'links_desc':
        return (
          (right.relation_count ?? 0) - (left.relation_count ?? 0) ||
          right.updated_at.localeCompare(left.updated_at) ||
          right.team_id.localeCompare(left.team_id) ||
          left.number - right.number
        );
      case 'status_asc': {
        const [leftCategory, leftPosition] = statusRank(left, options.context);
        const [rightCategory, rightPosition] = statusRank(
          right,
          options.context
        );
        return (
          leftCategory - rightCategory ||
          leftPosition - rightPosition ||
          PRIORITY_RANK[left.priority] - PRIORITY_RANK[right.priority] ||
          left.id.localeCompare(right.id)
        );
      }
      case 'key_asc':
        return (
          left.key
            .split('-')[0]
            ?.localeCompare(right.key.split('-')[0] ?? '') ||
          left.number - right.number
        );
      default:
        return 0;
    }
  };
  const ranked = (left: OrderedIssueRead, right: OrderedIssueRead): number => {
    if (options.completedByRecency === true) {
      const leftClosed = closedAt(left);
      const rightClosed = closedAt(right);
      if ((leftClosed === null) !== (rightClosed === null))
        return leftClosed === null ? -1 : 1;
      if (leftClosed !== null && rightClosed !== null)
        return (
          rightClosed.localeCompare(leftClosed) ||
          right.id.localeCompare(left.id)
        );
    }
    const leftMissing = lacksValue(left, ordering, options.rank);
    const rightMissing = lacksValue(right, ordering, options.rank);
    if (leftMissing !== rightMissing) return leftMissing ? 1 : -1;
    if (leftMissing) return 0;
    return direction * compare(left, right);
  };
  return indexed
    .sort(
      (left, right) =>
        ranked(left.issue, right.issue) || left.index - right.index
    )
    .map((entry) => entry.issue);
};

/** A change to one or many issues, in the shape a bulk patch takes. */
export interface IssueChange {
  title?: string;
  status_id?: string;
  priority?: IssuePriority;
  assignee_id?: string | null;
  estimate?: string | null;
  add_label_ids?: string[];
  remove_label_ids?: string[];
  project_id?: string | null;
  project_milestone_id?: string | null;
  cycle_id?: string | null;
  start_date?: string | null;
  due_date?: string | null;
  parent_id?: string | null;
  sort_order?: string;
}

/**
 * Lays a change over an issue, adding and removing labels rather than
 * replacing them. Triage sends the issue there with its real status kept, and
 * a real status takes an issue out of triage, as the server does.
 */
export const applyChange = (
  issue: OrderedIssueRead,
  change: IssueChange
): OrderedIssueRead => {
  const { add_label_ids, remove_label_ids, ...rest } = change;
  const { status_id: statusId, ...others } = rest;
  const fields =
    statusId === undefined
      ? others
      : statusId === TRIAGE_STATUS_ID
        ? { ...others, in_triage: true }
        : issue.in_triage === true
          ? { ...others, status_id: statusId, in_triage: false }
          : { ...others, status_id: statusId };
  let labelIds = issue.label_ids;
  if (remove_label_ids !== undefined) {
    labelIds = labelIds.filter((id) => !remove_label_ids.includes(id));
  }
  if (add_label_ids !== undefined) {
    labelIds = [
      ...labelIds,
      ...add_label_ids.filter((id) => !labelIds.includes(id)),
    ];
  }
  const cleared =
    fields.project_id !== undefined &&
    fields.project_id !== issue.project_id &&
    fields.project_milestone_id === undefined
      ? { project_milestone_id: null }
      : {};
  return { ...issue, ...fields, ...cleared, label_ids: labelIds };
};

/** Whether a change would leave an issue as it is. */
export const changeIsNoop = (
  issue: OrderedIssueRead,
  change: IssueChange
): boolean => {
  const next = applyChange(issue, change);
  return (
    next.title === issue.title &&
    next.status_id === issue.status_id &&
    shownStatusId(next) === shownStatusId(issue) &&
    next.priority === issue.priority &&
    next.assignee_id === issue.assignee_id &&
    next.estimate === issue.estimate &&
    next.project_id === issue.project_id &&
    (next.project_milestone_id ?? null) ===
      (issue.project_milestone_id ?? null) &&
    next.cycle_id === issue.cycle_id &&
    (next.start_date ?? null) === (issue.start_date ?? null) &&
    (next.due_date ?? null) === (issue.due_date ?? null) &&
    (next.parent_id ?? null) === (issue.parent_id ?? null) &&
    (next.sort_order ?? null) === (issue.sort_order ?? null) &&
    sameList([...next.label_ids].sort(), [...issue.label_ids].sort())
  );
};

/** The status in the issue's own team that a status group key names. */
export const statusForKey = (
  issue: OrderedIssueRead,
  key: string,
  context: IssueContext
): ScopedStatus | undefined =>
  context.statuses.find(
    (status) =>
      statusGroupKey(status) === key &&
      (status.team_id === undefined || status.team_id === issue.team_id)
  );

/** The labels in the issue's own team that a label group key names. */
const labelsForKey = (
  issue: OrderedIssueRead,
  key: string,
  context: IssueContext
): ScopedLabel[] =>
  context.labels.filter(
    (label) =>
      labelGroupKey(label) === key &&
      (label.team_id === undefined || label.team_id === issue.team_id)
  );

/**
 * The change that moves an issue into another column of a label group
 * grouping: the label it holds from the group swapped for the target's, or
 * every label of the group dropped for No <group>. In a group that allows
 * several labels only the source column's label is dropped and the others
 * stay. Answers null when the issue's team has no label of that name in the
 * group.
 */
const labelGroupMove = (
  issue: OrderedIssueRead,
  field: LabelGroupField,
  fromKey: string,
  toKey: string,
  context: IssueContext
): IssueChange | null => {
  const members = labelGroupMembers(field, context);
  const memberIds = new Set(members.map((label) => label.id));
  const carried = issue.label_ids.filter((id) => memberIds.has(id));
  if (toKey === NONE) {
    return carried.length === 0 ? {} : { remove_label_ids: carried };
  }
  const adding = [
    ...new Set(
      members
        .filter(
          (label) =>
            labelGroupKey(label) === toKey &&
            (label.team_id === undefined || label.team_id === issue.team_id)
        )
        .map((label) => label.id)
    ),
  ];
  if (adding.length === 0) return null;
  const multiple = groupAllowsMultiple(issue, field, context);
  const dropping = carried.filter(
    (id) =>
      !adding.includes(id) &&
      (!multiple ||
        members.some(
          (label) => label.id === id && labelGroupKey(label) === fromKey
        ))
  );
  const missing = adding.filter((id) => !issue.label_ids.includes(id));
  if (multiple && missing.length === 0) {
    return dropping.length === 0 ? {} : { remove_label_ids: dropping };
  }
  return {
    add_label_ids: multiple ? missing : adding,
    ...(dropping.length === 0 ? {} : { remove_label_ids: dropping }),
  };
};

/**
 * The change that moves an issue from one group to another: the grouped
 * property set to the target's value. A label move swaps the source label
 * for the target one and keeps the rest. Answers null when the target cannot
 * be expressed for this issue, such as a status or cycle another team has and
 * this issue's team does not, or a parent, team or SLA column, which only
 * shows where an issue sits.
 */
export const moveChange = (
  issue: OrderedIssueRead,
  field: GroupField,
  fromKey: string,
  toKey: string,
  context: IssueContext
): IssueChange | null => {
  if (fromKey === toKey) return {};
  switch (field) {
    case 'status': {
      if (toKey === TRIAGE_GROUP_KEY) return { status_id: TRIAGE_STATUS_ID };
      const status = statusForKey(issue, toKey, context);
      return status === undefined ? null : { status_id: status.id };
    }
    case 'assignee':
      return { assignee_id: toKey === NONE ? null : toKey };
    case 'priority':
      return (PRIORITIES as string[]).includes(toKey)
        ? { priority: toKey as IssuePriority }
        : null;
    case 'label': {
      const removing =
        fromKey === NONE
          ? []
          : labelsForKey(issue, fromKey, context).map((label) => label.id);
      if (toKey === NONE) {
        return { remove_label_ids: issue.label_ids };
      }
      const adding = labelsForKey(issue, toKey, context).map(
        (label) => label.id
      );
      if (adding.length === 0) return null;
      const replaced = replacedSiblings(
        context.labels,
        issue.label_ids,
        adding
      );
      const dropping = [...new Set([...removing, ...replaced])];
      return {
        add_label_ids: adding,
        ...(dropping.length === 0 ? {} : { remove_label_ids: dropping }),
      };
    }
    case 'milestone': {
      if (toKey === NONE) return { project_milestone_id: null };
      const milestone = context.milestones?.find(
        (entry) => entry.milestone_id === toKey
      );
      return milestone === undefined ||
        milestone.project_id !== issue.project_id
        ? null
        : { project_milestone_id: milestone.milestone_id };
    }
    case 'project': {
      if (toKey === NONE) return { project_id: null };
      const project = context.projects.find(
        (entry) => entry.project_id === toKey
      );
      return project === undefined ||
        (project.team_id !== issue.team_id &&
          !project.team_ids.includes(issue.team_id))
        ? null
        : { project_id: project.project_id };
    }
    case 'cycle': {
      if (toKey === NONE) return { cycle_id: null };
      const cycle = context.cycles.find((entry) => entry.cycle_id === toKey);
      return cycle === undefined || cycle.team_id !== issue.team_id
        ? null
        : { cycle_id: cycle.cycle_id };
    }
    case 'parent':
    case 'team':
    case 'sla':
    case 'release':
      return null;
    case 'customer':
      return {};
    default:
      return isLabelGroupField(field)
        ? labelGroupMove(issue, field, fromKey, toKey, context)
        : {};
  }
};

/** The requests a drop between customer columns files and withdraws. */
export interface CustomerMove {
  /** The customer a request is filed for, when the issue lacks one. */
  add?: string;
  /** The customer whose request the drop withdraws, once confirmed. */
  remove?: string;
}

/**
 * What dragging an issue from one customer column to another asks for: a
 * request for the target customer unless one is held, and the withdrawal of
 * the source customer's request. No customer files and withdraws nothing.
 */
export const customerMove = (
  issue: Pick<OrderedIssueRead, 'id'>,
  fromKey: string,
  toKey: string,
  context: Pick<IssueContext, 'customerRequests'>
): CustomerMove => {
  if (fromKey === toKey) return {};
  const held = context.customerRequests?.get(issue.id) ?? [];
  return {
    ...(toKey === NONE || held.includes(toKey) ? {} : { add: toKey }),
    ...(fromKey === NONE || !held.includes(fromKey) ? {} : { remove: fromKey }),
  };
};

/**
 * The manual order key for a card dropped at `index` in a column, reading
 * the neighbours it lands between. Cards never placed sort last, so a drop
 * among them lands just after the last placed card.
 */
export const orderKeyAt = (
  column: OrderedIssueRead[],
  index: number,
  movingId: string
): string => {
  const others = column.filter((issue) => issue.id !== movingId);
  const before = others
    .slice(0, index)
    .map((issue) => issue.sort_order ?? null)
    .filter((key): key is string => key !== null)
    .pop();
  const afterIssue = others[index];
  const after = afterIssue?.sort_order ?? null;
  try {
    return orderBetween(before, after);
  } catch {
    return orderBetween(before, undefined);
  }
};

/** One issue's new manual position, as a keyboard reorder writes it. */
export interface ManualPlacement {
  id: string;
  sort_order: string;
}

/**
 * The manual positions that move one issue a step up or down past its
 * neighbour, given the rows it sits among in display order. Two placed issues
 * swap with one new key. When either has never been placed, every unplaced row
 * up to the pair is placed too, in its shown order, since unplaced rows always
 * sort last and a key for the moving issue alone would not land it beside its
 * neighbour. `reverse` is a manual order read backwards, where keys fall down
 * the list. Null when the issue is at that end of the rows or no key fits.
 */
export const manualMoveKeys = (
  rows: readonly OrderedIssueRead[],
  movingId: string,
  step: 1 | -1,
  reverse = false
): ManualPlacement[] | null => {
  const from = rows.findIndex((issue) => issue.id === movingId);
  const to = from + step;
  if (from < 0 || to < 0 || to >= rows.length) return null;
  const moving = rows[from];
  const neighbour = rows[to];
  if (moving === undefined || neighbour === undefined) return null;
  const moved = [...rows];
  moved[from] = neighbour;
  moved[to] = moving;
  const keyOf = (issue: OrderedIssueRead | undefined): string | null =>
    issue?.sort_order ?? null;
  try {
    if (keyOf(moving) !== null && keyOf(neighbour) !== null) {
      const above = keyOf(moved[to - 1]);
      const below = keyOf(moved[to + 1]);
      return [
        {
          id: movingId,
          sort_order: reverse
            ? orderBetween(below, above)
            : orderBetween(above, below),
        },
      ];
    }
    const firstLoose = rows.findIndex((issue) => keyOf(issue) === null);
    const start = Math.min(from, to, firstLoose);
    const end = Math.max(from, to);
    let bound = keyOf(moved[start - 1]);
    const placements: ManualPlacement[] = [];
    for (let at = start; at <= end; at += 1) {
      const issue = moved[at];
      if (issue === undefined) continue;
      bound = reverse
        ? orderBetween(null, bound)
        : orderBetween(bound, undefined);
      placements.push({ id: issue.id, sort_order: bound });
    }
    return placements;
  } catch {
    return null;
  }
};

/**
 * The manual positions that move several issues one step up or down together,
 * given the rows they sit among in display order. The issue furthest in the
 * direction moves first, so a block keeps its shape. An issue at that end of
 * the rows stays, and so does one held back by another moving issue that could
 * not move. `reverse` is a manual order read backwards. Null when nothing would
 * move or no key fits.
 */
export const manualStepKeys = (
  rows: readonly OrderedIssueRead[],
  movingIds: readonly string[],
  step: 1 | -1,
  reverse = false
): ManualPlacement[] | null => {
  const ids = new Set(movingIds);
  const working = [...rows];
  const leading = step === -1 ? [...rows] : [...rows].reverse();
  const keys = new Map<string, string>();
  for (const { id } of leading) {
    if (!ids.has(id)) continue;
    const from = working.findIndex((issue) => issue.id === id);
    const moving = working[from];
    const neighbour = working[from + step];
    if (moving === undefined || neighbour === undefined) continue;
    if (ids.has(neighbour.id)) continue;
    const placements = manualMoveKeys(working, id, step, reverse);
    if (placements === null) return null;
    for (const { id: placed, sort_order } of placements) {
      keys.set(placed, sort_order);
      const at = working.findIndex((issue) => issue.id === placed);
      const issue = working[at];
      if (issue !== undefined) working[at] = { ...issue, sort_order };
    }
    const shifted = working[from];
    const passed = working[from + step];
    if (shifted === undefined || passed === undefined) continue;
    working[from] = passed;
    working[from + step] = shifted;
  }
  if (keys.size === 0) return null;
  return [...keys].map(([id, sort_order]) => ({ id, sort_order }));
};

/**
 * The manual positions that send issues to the top or bottom of the rows they
 * sit among, in display order, keeping their relative order. Moving to the top
 * keys only the moving issues, just ahead of the first other row. Moving to the
 * bottom also places every unplaced row left behind, in its shown order, since
 * unplaced rows always sort last. `reverse` is a manual order read backwards,
 * where keys fall down the list. Null when nothing would move or no key fits.
 */
export const manualEdgeKeys = (
  rows: readonly OrderedIssueRead[],
  movingIds: readonly string[],
  edge: 'top' | 'bottom',
  reverse = false
): ManualPlacement[] | null => {
  const ids = new Set(movingIds);
  const moving = rows.filter((issue) => ids.has(issue.id));
  if (moving.length === 0) return null;
  const others = rows.filter((issue) => !ids.has(issue.id));
  const moved =
    edge === 'top' ? [...moving, ...others] : [...others, ...moving];
  if (moved.every((issue, at) => issue.id === rows[at]?.id)) return null;
  const down = (bound: string | null): string =>
    reverse ? orderBetween(null, bound) : orderBetween(bound, undefined);
  const up = (bound: string | null): string =>
    reverse ? orderBetween(bound, undefined) : orderBetween(null, bound);
  try {
    if (edge === 'top') {
      let bound = others[0]?.sort_order ?? null;
      const placements: ManualPlacement[] = [];
      for (const issue of [...moving].reverse()) {
        bound = up(bound);
        placements.unshift({ id: issue.id, sort_order: bound });
      }
      return placements;
    }
    const firstLoose = others.findIndex(
      (issue) => (issue.sort_order ?? null) === null
    );
    const start = firstLoose < 0 ? others.length : firstLoose;
    let bound = others[start - 1]?.sort_order ?? null;
    const placements: ManualPlacement[] = [];
    for (const issue of moved.slice(start)) {
      bound = down(bound);
      placements.push({ id: issue.id, sort_order: bound });
    }
    return placements;
  } catch {
    return null;
  }
};

/**
 * Whether a view's visibility can be changed by the caller, and where it starts.
 * Only a view without a team moves, a guest cannot publish one, and only its
 * owner may take a workspace view back to private.
 */
export const viewVisibility = (
  view: Pick<SavedViewDisplayRead, 'team_id' | 'scope' | 'owner_id'>,
  userId: string | undefined,
  role: string | null | undefined
): { rescopable: boolean; initialShared: boolean } => {
  const initialShared = view.scope === 'workspace';
  const rescopable =
    view.team_id === null &&
    (initialShared ? view.owner_id === userId : role !== 'guest');
  return { rescopable, initialShared };
};

/** The `shared` change a details save sends, empty when the visibility held. */
export const sharedChange = (
  view: Pick<SavedViewDisplayRead, 'team_id' | 'scope'>,
  shared: boolean
): { shared?: boolean } =>
  view.team_id === null && shared !== (view.scope === 'workspace')
    ? { shared }
    : {};

/**
 * The team ids a view's team clauses ask for by name, top level and in groups.
 * A team the view names stays in reach after it retires.
 */
export const namedTeamIds = (
  state: Pick<ViewState, 'filters' | 'groups'>
): Set<string> =>
  new Set(
    [...state.filters, ...state.groups.flatMap((group) => group.filters)]
      .filter((clause) => clause.field === 'team' && clause.op === 'is')
      .flatMap((clause) => clause.values)
      .filter((value) => value !== MY_TEAMS)
  );
