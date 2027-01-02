/**
 * The response properties the API documents as a plain string or number but
 * only ever fills from a closed set, which the application's types name. The
 * schema generator checks each against its set, so a response is held to the
 * same values the types promise. Every list here is checked at compile time
 * to name every member of its type, so a value the type gains is a value the
 * schema accepts.
 */

import type {
  ArchivePeriodMonths,
  AutoClosePeriodMonths,
  BillingInterval,
  DigestCadence,
  EstimateScale,
  GithubThread,
  InboxKind,
  InitiativeStatus,
  InviteRole,
  IssueListSort,
  IssuePriority,
  JiraEpicsAs,
  LinkTypeRead,
  ProjectHealth,
  ProjectIconName,
  ProjectStatus,
  ProjectUpdateInterval,
  DateResolution,
  FormFieldType,
  PullRequestCiState,
  PullRequestReviewState,
  RecurringPausedReason,
  ReleaseSource,
  SignInMethod,
  StatusCategory,
  SubscriptionReason,
  WebhookDeliveryAction,
  WebhookResourceType,
  ViewColor,
  ViewGroupBy,
  ViewKind,
  ViewLayout,
  ViewScope,
  ViewVisibleProperty,
  WorkingDay,
} from '../types/Api';
import type { Narrowings, PrefixedString } from './schemaGenerator';

/**
 * Returns a list of every member of the union `T`, and fails to compile when
 * the list leaves one out.
 *
 * @returns A function that takes the list and returns it unchanged.
 */
const every =
  <T extends string | number>() =>
  <const L extends readonly T[]>(
    values: L & ([Exclude<T, L[number]>] extends [never] ? unknown : never)
  ): L =>
    values;

const labelGroup: PrefixedString = { prefix: 'label_group:' };

const viewGroupBys = [
  ...every<Exclude<ViewGroupBy, `label_group:${string}`>>()([
    'status',
    'assignee',
    'priority',
    'label',
    'milestone',
    'project',
    'cycle',
    'parent',
    'team',
    'sla',
    'customer',
    'release',
  ]),
  labelGroup,
];

const issueListSorts = every<IssueListSort>()([
  'updated_desc',
  'created_desc',
  'key_asc',
  'priority_desc',
  'due_asc',
  'sla_asc',
  'status_asc',
  'start_asc',
  'estimate_desc',
  'customer_requests_desc',
  'customer_important_desc',
  'customer_revenue_desc',
  'completed_desc',
  'links_desc',
  'manual',
]);

const statusCategories = every<StatusCategory>()([
  'backlog',
  'unstarted',
  'started',
  'completed',
  'cancelled',
]);

const priorities = every<IssuePriority>()([
  'none',
  'urgent',
  'high',
  'medium',
  'low',
]);

const projectIcons = every<ProjectIconName>()([
  'box',
  'rocket',
  'target',
  'flag',
  'zap',
  'star',
  'bug',
  'book',
  'code',
  'globe',
  'heart',
  'layers',
  'shield',
  'sparkles',
  'users',
  'wrench',
]);

const inboxKinds = every<InboxKind>()([
  'assigned',
  'mentioned',
  'commented',
  'status_changed',
  'subscribed',
  'project_update',
  'project_update_comment',
  'project_update_due',
  'initiative_update_due',
  'due_soon',
  'overdue',
  'reminder',
  'standup_digest',
  'sla_at_risk',
  'sla_breached',
  'review_requested',
  'triage_new',
  'view_issue_added',
  'view_project_added',
  'project_lead_assigned',
  'project_member_added',
  'initiative_owner_assigned',
  'reaction',
  'issue_completed',
  'issue_cancelled',
  'priority_urgent',
  'blocking_changed',
  'document_comment',
  'team_issue_created',
  'channel_disabled',
  'export_ready',
  'export_failed',
  'import_ready',
  'import_failed',
  'issue_limit_reached',
  'app_approval_requested',
  'app_approval_decided',
]);

const releaseSources = every<ReleaseSource>()([
  'manual',
  'api',
  'github_deployment',
  'github_tag',
  'github_release',
]);

const periodMonths = every<ArchivePeriodMonths & AutoClosePeriodMonths>()([
  1, 3, 6, 9, 12,
]);

const projectHealths = every<ProjectHealth>()([
  'on_track',
  'at_risk',
  'off_track',
]);

const projectStatuses = every<ProjectStatus>()([
  'backlog',
  'planned',
  'in_progress',
  'paused',
  'completed',
  'canceled',
]);

const dateResolutions = every<DateResolution>()([
  'day',
  'month',
  'quarter',
  'half',
  'year',
]);

const updateIntervals = every<ProjectUpdateInterval>()([0, 7, 14, 30]);

/** Every narrowed response property, keyed as the generated schemas are. */
export const SCHEMA_NARROWINGS: Narrowings = {
  ArchiveSettingsRead: { period_months: periodMonths },
  AutoCloseSettingsRead: { period_months: periodMonths },
  BillingRead: {
    billing_interval: every<BillingInterval>()(['month', 'year']),
  },
  BoardColumn: { category: statusCategories },
  FormFieldBlueprint: {
    type: every<FormFieldType>()([
      'short_text',
      'long_text',
      'select',
      'checkbox',
    ]),
  },
  FormOptionBlueprint: { priority: priorities },
  GithubThread: {
    kind: every<GithubThread['kind']>()(['pull_request', 'issue']),
  },
  IssueBlueprint: { priority: priorities },
  InviteCreated: {
    role: every<InviteRole>()(['admin', 'member', 'guest', 'viewer']),
  },
  InviteRead: {
    role: every<InviteRole>()(['admin', 'member', 'guest', 'viewer']),
  },
  JiraProjectMappingRead: {
    epics_as: every<JiraEpicsAs>()(['projects', 'parents']),
  },
  JiraProjectPreviewRead: {
    epics_as: every<JiraEpicsAs>()(['projects', 'parents']),
  },
  LinkRead: {
    type: every<LinkTypeRead>()([
      'blocks',
      'blocked_by',
      'relates_to',
      'duplicate_of',
      'duplicated_by',
    ]),
  },
  LinkStatusRead: { category: statusCategories },
  NotificationRead: { kind: inboxKinds },
  InitiativeRead: { update_interval_days: updateIntervals },
  ProjectBlueprint: {
    icon: projectIcons,
    priority: priorities,
    status: projectStatuses,
  },
  ProjectRead: { icon: projectIcons, update_interval_days: updateIntervals },
  PulseItemRead: { project_icon: projectIcons },
  ReleaseIssueRead: { status_category: statusCategories },
  ReleaseDetailRead: { source: releaseSources },
  ReleaseRead: { source: releaseSources },
  ReleaseStageRead: { source: releaseSources },
  ReviewItemRead: {
    review_state: every<PullRequestReviewState>()([
      'none',
      'pending',
      'approved',
      'changes_requested',
    ]),
    ci_state: every<PullRequestCiState>()([
      'none',
      'pending',
      'success',
      'failure',
    ]),
  },
  RoadmapEntryRead: {
    icon: projectIcons,
    health: projectHealths,
    priority: priorities,
  },
  SearchInitiativeRead: {
    health: projectHealths,
    target_date_resolution: dateResolutions,
    status: every<InitiativeStatus>()(['planned', 'active', 'completed']),
  },
  SearchProjectRead: {
    health: projectHealths,
    status: projectStatuses,
    target_date_resolution: dateResolutions,
  },
  SearchResultRead: { status_category: statusCategories },
  SimilarIssueRead: { status_category: statusCategories },
  StandupDigest: { cadence: every<DigestCadence>()(['daily', 'weekly']) },
  StandupProjectUpdate: { health: projectHealths },
  SubscriberRead: {
    reason: every<SubscriptionReason>()([
      'creator',
      'assignee',
      'commenter',
      'mentioned',
      'manual',
    ]),
  },
  TeamRead: {
    estimate_scale: every<EstimateScale>()([
      'off',
      'exponential',
      'fibonacci',
      'linear',
      'tshirt',
    ]),
  },
  UserRead: { priority_kinds: inboxKinds },
  DisplayOptionsBody: {
    group_by: [labelGroup],
    sub_group_by: [labelGroup],
  },
  RecurringRead: {
    paused_reason: every<RecurringPausedReason>()([
      'template_deleted',
      'creator_cannot_write',
      'create_failed',
    ]),
  },
  ViewRead: {
    color: every<ViewColor>()([
      'gray',
      'red',
      'orange',
      'yellow',
      'green',
      'teal',
      'blue',
      'indigo',
      'purple',
      'pink',
    ]),
    group_by: viewGroupBys,
    kind: every<ViewKind>()(['list', 'board']),
    layout: every<ViewLayout>()(['list', 'board']),
    ordering: issueListSorts,
    scope: every<ViewScope>()(['personal', 'team', 'workspace']),
    sort: issueListSorts.filter((sort) => sort !== 'manual'),
    sub_group_by: viewGroupBys,
    visible_properties: every<ViewVisibleProperty>()([
      'id',
      'status',
      'priority',
      'assignee',
      'labels',
      'estimate',
      'start_date',
      'due_date',
      'project',
      'cycle',
      'parent',
      'sub_issues',
      'pull_requests',
      'milestone',
      'links',
      'created_at',
      'updated_at',
      'time_in_status',
      'release',
      'sla',
      'customers',
      'customer_revenue',
    ]),
  },
  WebhookDeliveryRead: {
    action: every<WebhookDeliveryAction>()([
      'create',
      'update',
      'remove',
      'ping',
    ]),
  },
  WebhookEndpointRead: {
    resource_types: every<WebhookResourceType>()([
      'issues',
      'comments',
      'projects',
      'project_updates',
      'cycles',
      'labels',
      'documents',
      'initiatives',
      'initiative_updates',
      'customers',
      'customer_requests',
    ]),
  },
  WorkspaceRead: {
    auth_policy_allowed_methods: every<SignInMethod>()([
      'password',
      'google',
      'github',
      'apple',
      'passkey',
    ]),
    project_update_interval_days: updateIntervals,
  },
  WorkingHours: {
    days: every<WorkingDay>()([
      'mon',
      'tue',
      'wed',
      'thu',
      'fri',
      'sat',
      'sun',
    ]),
  },
};
