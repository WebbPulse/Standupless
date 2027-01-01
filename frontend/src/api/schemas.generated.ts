/**
 * Runtime schemas for every body the Standupless API answers with, generated
 * from backend/openapi.json by `npm run generate:api-schemas`. Edit the
 * backend models and regenerate rather than editing this file.
 */

import { z } from 'zod';

/** One workspace as the account deletion plan names it. */
export const WorkspaceSummaryReadSchema = z.looseObject({
  deletion_scheduled: z.boolean().default(false),
  id: z.string(),
  name: z.string(),
  slug: z.string(),
});

/** What deleting the caller's account would do to each workspace they are in. */
export const AccountDeletionPlanReadSchema = z.looseObject({
  blocking: z.array(WorkspaceSummaryReadSchema),
  deleted_with_account: z.array(WorkspaceSummaryReadSchema),
  leaving: z.array(WorkspaceSummaryReadSchema),
});

/** One activity row as the API returns it. */
export const ActivityReadSchema = z.looseObject({
  activity_id: z.string(),
  actor_id: z.string(),
  actor_kind: z.enum(['user', 'system', 'github', 'app']),
  created_at: z.string(),
  field: z.string().nullable().default(null),
  from: z.unknown().default(null),
  issue_id: z.string(),
  kind: z.enum([
    'created',
    'field_changed',
    'link_added',
    'link_removed',
    'child_added',
    'child_removed',
    'archived',
    'unarchived',
    'deleted',
    'restored',
    'subscriber_added',
    'subscriber_removed',
    'mentioned',
    'thread_resolved',
    'thread_unresolved',
    'attachment_added',
  ]),
  release_id: z.string().nullable().default(null),
  source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  to: z.unknown().default(null),
});

/** The `ActivityListRead` response shape. */
export const ActivityListReadSchema = z.looseObject({
  activity: z.array(ActivityReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** What one activity says, Linear's `AgentActivityContent`. */
export const ActivityContentSchema = z.looseObject({
  action: z.string().nullable().default(null),
  body: z.string().nullable().default(null),
  parameter: z.string().nullable().default(null),
  result: z.string().nullable().default(null),
  type: z.enum([
    'thought',
    'action',
    'elicitation',
    'response',
    'error',
    'prompt',
  ]),
});

/** One session activity as every surface renders it. */
export const AgentActivityReadSchema = z.looseObject({
  actor_kind: z.enum(['app', 'user']),
  author_id: z.string(),
  content: ActivityContentSchema,
  created_at: z.string(),
  ephemeral: z.boolean(),
  id: z.string(),
  issue_id: z.string(),
  session_id: z.string(),
  signal: z
    .enum(['stop', 'auth', 'select', 'continue'])
    .nullable()
    .default(null),
  source_comment_id: z.string().nullable().default(null),
});

/** The `AgentActivityListRead` response shape. */
export const AgentActivityListReadSchema = z.looseObject({
  items: z.array(AgentActivityReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** One agent of the workspace. */
export const AgentReadSchema = z.looseObject({
  aliases: z.array(z.string()).default(() => []),
  avatar_url: z.string().nullable().default(null),
  created_at: z.string(),
  description: z.string().default(''),
  full_name: z.string().default(''),
  id: z.string(),
  joined_at: z.string(),
  name: z.string(),
  status: z.enum(['active', 'suspended']).default('active'),
});

/** The body the agents list answers with. */
export const AgentListReadSchema = z.looseObject({
  agents: z.array(AgentReadSchema),
});

/** One entry of the caller's own agent profile trail. */
export const AgentProfileEventReadSchema = z.looseObject({
  audit_id: z.string(),
  created_at: z.string(),
  event: z.string(),
  event_label: z.string(),
  ip: z.string().default(''),
  profile: z.string(),
  source: z.string(),
  version: z.number().nullable().default(null),
});

/** One page of the caller's agent profile trail, newest first. */
export const AgentProfileActivityReadSchema = z.looseObject({
  events: z.array(AgentProfileEventReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** One profile as its owner lists it. */
export const AgentProfileReadSchema = z.looseObject({
  created_at: z.string(),
  file_count: z.number(),
  latest_version: z.number(),
  name: z.string(),
  note: z.string().default(''),
  total_bytes: z.number(),
  updated_at: z.string(),
});

/** Every profile the caller keeps, in name order, with the limits a save is held to. */
export const AgentProfileListReadSchema = z.looseObject({
  max_profiles: z.number(),
  profiles: z.array(AgentProfileReadSchema),
  versions_kept: z.number(),
});

/** One file of a profile: the root it lives under, its path relative to that root, and its text. */
export const AgentProfileFileSchema = z.looseObject({
  content: z.string(),
  path: z.string(),
  root: z.enum(['home', 'project', 'memory']),
});

/** One version's files, and what each root means on the machine restoring them. */
export const AgentProfileSnapshotReadSchema = z.looseObject({
  created_at: z.string(),
  files: z.array(AgentProfileFileSchema),
  latest_version: z.number(),
  name: z.string(),
  note: z.string().default(''),
  roots: z.record(z.string(), z.string()),
  sha256: z.string(),
  version: z.number(),
});

/** One kept version of a profile. */
export const AgentProfileVersionReadSchema = z.looseObject({
  created_at: z.string(),
  file_count: z.number(),
  latest: z.boolean(),
  note: z.string().default(''),
  sha256: z.string(),
  source: z.string(),
  total_bytes: z.number(),
  version: z.number(),
});

/** A profile's kept versions, newest first. */
export const AgentProfileVersionListReadSchema = z.looseObject({
  latest_version: z.number(),
  name: z.string(),
  versions: z.array(AgentProfileVersionReadSchema),
  versions_kept: z.number(),
});

/** A link the agent offers out of its session, such as its own run page or a pull request. */
export const ExternalUrlSchema = z.looseObject({
  label: z.string(),
  url: z.string(),
});

/** One step of the plan an agent shows for its session, as Linear's plan items are. */
export const PlanStepSchema = z.looseObject({
  content: z.string(),
  status: z.enum(['pending', 'in_progress', 'completed', 'canceled']),
});

/** One agent session as every surface renders it. */
export const AgentSessionReadSchema = z.looseObject({
  agent_id: z.string(),
  created_at: z.string(),
  creator_id: z.string(),
  ended_at: z.string().nullable().default(null),
  external_urls: z.array(ExternalUrlSchema),
  id: z.string(),
  issue_id: z.string(),
  plan: z.array(PlanStepSchema),
  source_comment_id: z.string().nullable().default(null),
  started_at: z.string().nullable().default(null),
  state: z.enum(['pending', 'active', 'awaiting_input', 'error', 'complete']),
  updated_at: z.string(),
  workspace_id: z.string(),
});

/** Every session on one issue, oldest first. */
export const AgentSessionIssueListReadSchema = z.looseObject({
  items: z.array(AgentSessionReadSchema),
});

/** The `AgentSessionListRead` response shape. */
export const AgentSessionListReadSchema = z.looseObject({
  items: z.array(AgentSessionReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** The webhook an agent's session events are sent to. */
export const AgentWebhookReadSchema = z.looseObject({
  agent_id: z.string(),
  consecutive_failures: z.number().default(0),
  created_at: z.string(),
  created_by: z.string(),
  disabled_at: z.string().nullable().default(null),
  disabled_reason: z.string().nullable().default(null),
  enabled: z.boolean(),
  last_delivery_at: z.string().nullable().default(null),
  last_status: z.number().nullable().default(null),
  secret: z.string().nullable().default(null),
  secret_hint: z.string(),
  updated_at: z.string(),
  url: z.string(),
});

/** The 202 answer to an alert event. */
export const AlertAcceptedSchema = z.looseObject({
  alert_id: z.string(),
  dedup_key: z.string(),
  status: z.enum(['triggered', 'acknowledged', 'resolved', 'ignored']),
});

/** Where an alert's escalation stands. */
export const EscalationReadSchema = z.looseObject({
  cycle: z.number(),
  next_escalation_at: z.string().nullable(),
  policy_id: z.string(),
  responders: z.array(z.string()),
  started_at: z.string(),
  step_index: z.number(),
});

/** A link the sender attaches to an alert. */
export const LinkBodySchema = z.looseObject({
  href: z.string(),
  text: z.string().default(''),
});

/** One alert as the API returns it. */
export const AlertReadSchema = z.looseObject({
  acknowledged_at: z.string().nullable(),
  alert_id: z.string(),
  custom_details: z.record(
    z.string(),
    z.union([z.string(), z.number(), z.number(), z.boolean()])
  ),
  dedup_key: z.string(),
  escalation: EscalationReadSchema.nullable(),
  event_count: z.number(),
  integration_id: z.string(),
  links: z.array(LinkBodySchema),
  resolved_at: z.string().nullable(),
  severity: z.enum(['critical', 'error', 'warning', 'info']),
  source: z.string(),
  status: z.enum(['triggered', 'acknowledged', 'resolved']),
  summary: z.string(),
  team_id: z.string(),
  triggered_at: z.string(),
  updated_at: z.string(),
});

/** A team's alerts, newest first. */
export const AlertListReadSchema = z.looseObject({
  alerts: z.array(AlertReadSchema),
});

/** The one response that carries the plaintext key. */
export const ApiKeyCreatedSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  expires_at: z.string().nullable().default(null),
  key_id: z.string(),
  kind: z.enum(['user', 'workspace', 'agent']),
  last_used_at: z.string().nullable().default(null),
  name: z.string(),
  prefix: z.string(),
  revoked_at: z.string().nullable().default(null),
  scopes: z.array(z.string()),
  secret: z.string(),
  team_ids: z.array(z.string()).default(() => []),
});

/** One stored key as a listing renders it. Carries no credential. */
export const ApiKeyReadSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  expires_at: z.string().nullable().default(null),
  key_id: z.string(),
  kind: z.enum(['user', 'workspace', 'agent']),
  last_used_at: z.string().nullable().default(null),
  name: z.string(),
  prefix: z.string(),
  revoked_at: z.string().nullable().default(null),
  scopes: z.array(z.string()),
  team_ids: z.array(z.string()).default(() => []),
});

/** The list envelope, one plural key, per the contract's list shape. */
export const ApiKeyListReadSchema = z.looseObject({
  api_keys: z.array(ApiKeyReadSchema),
});

/** Who requested or decided, by display name. */
export const AppApprovalPersonReadSchema = z.looseObject({
  display_name: z.string(),
  id: z.string(),
});

/** One third-party app's approval record in this workspace. */
export const AppApprovalReadSchema = z.looseObject({
  client_id: z.string(),
  client_name: z.string(),
  decided_at: z.string().nullable().default(null),
  decided_by: AppApprovalPersonReadSchema.nullable().default(null),
  decision_reason: z.string().default(''),
  request_reason: z.string().default(''),
  requested_at: z.string().nullable().default(null),
  requested_by: AppApprovalPersonReadSchema.nullable().default(null),
  status: z.enum(['pending', 'approved', 'denied']),
  updated_at: z.string(),
});

/** What the request page shows: the app, where to resume, and any earlier decision. */
export const AppAccessRequestReadSchema = z.looseObject({
  approval: AppApprovalReadSchema.nullable().default(null),
  client_id: z.string(),
  client_name: z.string(),
  enabled: z.boolean(),
  return_to: z.string(),
  workspace_id: z.string(),
  workspace_name: z.string(),
});

/** Every approval record in this workspace, and whether approvals are required. */
export const AppApprovalListReadSchema = z.looseObject({
  approvals: z.array(AppApprovalReadSchema),
  enabled: z.boolean(),
});

/** One approved email domain. */
export const ApprovedDomainReadSchema = z.looseObject({
  added_at: z.string(),
  added_by: z.string(),
  domain: z.string(),
});

/** Every approved email domain of one workspace. */
export const ApprovedDomainListReadSchema = z.looseObject({
  domains: z.array(ApprovedDomainReadSchema),
});

/** A team's auto-archive setting as the API returns it. */
export const ArchiveSettingsReadSchema = z.looseObject({
  period_months: z.union([
    z.literal(1),
    z.literal(3),
    z.literal(6),
    z.literal(9),
    z.literal(12),
  ]),
  team_id: z.string(),
  updated_at: z.string().nullable().default(null),
});

/** One single choice custom field of a project that could set the status instead of the section. */
export const AsanaStatusFieldReadSchema = z.looseObject({
  gid: z.string(),
  name: z.string(),
  options: z.array(z.string()),
});

/** Where one section or option of a project lands. */
export const AsanaStatusPlanReadSchema = z.looseObject({
  source: z.string(),
  status_id: z.string(),
  status_name: z.string(),
});

/** What importing one Asana project would do. */
export const AsanaProjectPreviewReadSchema = z.looseObject({
  completed_count: z.number(),
  create_project: z.boolean(),
  name: z.string(),
  project_gid: z.string(),
  sections: z.array(z.string()),
  status_field_gid: z.string().nullable().default(null),
  status_field_name: z.string().nullable().default(null),
  status_fields: z.array(AsanaStatusFieldReadSchema),
  statuses: z.array(AsanaStatusPlanReadSchema),
  task_count: z.number(),
  team_id: z.string(),
});

/** What an Asana import would do, project by project, read from Asana without writing anything. */
export const AsanaImportPreviewReadSchema = z.looseObject({
  projects: z.array(AsanaProjectPreviewReadSchema),
});

/** One project the token can read in Asana. */
export const AsanaProjectReadSchema = z.looseObject({
  archived: z.boolean(),
  completed: z.boolean(),
  gid: z.string(),
  name: z.string(),
  team_name: z.string().nullable().default(null),
  url: z.string().nullable().default(null),
  workspace_gid: z.string(),
  workspace_name: z.string(),
});

/** Every project the token can read across its Asana workspaces. */
export const AsanaProjectListReadSchema = z.looseObject({
  items: z.array(AsanaProjectReadSchema),
});

/** One attachment as the API returns it. */
export const AttachmentReadSchema = z.looseObject({
  attachment_id: z.string(),
  content_type: z.string().nullable().default(null),
  created_at: z.string(),
  favicon_url: z.string().nullable().default(null),
  issue_id: z.string(),
  kind: z.enum(['url', 'file']),
  s3_key: z.string().nullable().default(null),
  size_bytes: z.number().nullable().default(null),
  team_id: z.string(),
  title: z.string(),
  uploaded_by: z.string(),
  url: z.string().nullable().default(null),
  workspace_id: z.string(),
});

/** The `AttachmentListRead` response shape. */
export const AttachmentListReadSchema = z.looseObject({
  attachments: z.array(AttachmentReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** One audit entry: what happened, to what, by whom, through which client and from where. */
export const AuditEventReadSchema = z.looseObject({
  actor_id: z.string(),
  actor_kind: z.string(),
  actor_name: z.string().default(''),
  after: z.record(z.string(), z.unknown()).nullable().default(null),
  amr: z.array(z.string()).default(() => []),
  audit_id: z.string(),
  before: z.record(z.string(), z.unknown()).nullable().default(null),
  created_at: z.string(),
  event: z.string(),
  event_label: z.string(),
  ip: z.string().default(''),
  source: z.string(),
  target_id: z.string().default(''),
  target_label: z.string().default(''),
  target_type: z.string().default(''),
});

/** One event the log can record, as a filter option. */
export const AuditEventTypeSchema = z.looseObject({
  key: z.string(),
  label: z.string(),
});

/** One page of the audit log, newest first, and whether the plan includes it. */
export const AuditLogReadSchema = z.looseObject({
  available: z.boolean(),
  event_types: z.array(AuditEventTypeSchema),
  events: z.array(AuditEventReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** The workspace's authentication policy and whether its plan allows turning it on. */
export const AuthPolicyReadSchema = z.looseObject({
  allowed_methods: z.array(
    z.enum(['password', 'google', 'github', 'apple', 'passkey'])
  ),
  available: z.boolean(),
  current_method: z
    .enum(['password', 'google', 'github', 'apple', 'passkey'])
    .nullable()
    .default(null),
  require_two_factor: z.boolean(),
  updated_at: z.string().nullable().default(null),
  updated_by: z.string().nullable().default(null),
});

/** A team's auto-close setting as the API returns it. */
export const AutoCloseSettingsReadSchema = z.looseObject({
  enabled: z.boolean(),
  period_months: z
    .union([
      z.literal(1),
      z.literal(3),
      z.literal(6),
      z.literal(9),
      z.literal(12),
    ])
    .nullable()
    .default(null),
  status_id: z.string().nullable().default(null),
  team_id: z.string(),
  updated_at: z.string().nullable().default(null),
});

/** A workspace's plan, subscription and the ceilings and features that plan grants. */
export const BillingReadSchema = z.looseObject({
  billed_seats: z.number().nullable().default(null),
  billing_enabled: z.boolean(),
  billing_interval: z.enum(['month', 'year']).nullable().default(null),
  business_available: z.boolean(),
  cancel_at_period_end: z.boolean().default(false),
  comp_expires_at: z.string().nullable().default(null),
  comp_plan: z.string().nullable().default(null),
  current_period_end: z.string().nullable().default(null),
  features: z.array(z.string()).default(() => []),
  guests_per_seat: z.number(),
  has_billing_account: z.boolean().default(false),
  issue_limit: z.number().nullable().default(null),
  limits: z.record(z.string(), z.number()).default(() => ({})),
  monthly_requests: z.number().nullable().default(null),
  plan: z.string(),
  pro_available: z.boolean().default(false),
  seats_in_use: z.number(),
  storage_bytes: z.number(),
  subscription_status: z.string().nullable().default(null),
});

/** A hosted Stripe page the browser is sent to. */
export const BillingSessionReadSchema = z.looseObject({ url: z.string() });

/** An issue's direct-child rollup as the API returns it. */
export const ProgressReadSchema = z.looseObject({
  completed: z.number().default(0),
  total: z.number().default(0),
});

/** One issue as the board and the column route return it, the M2 shape. */
export const ViewIssueReadSchema = z.looseObject({
  assignee_id: z.string().nullable().default(null),
  body: z.string().nullable().default(null),
  created_at: z.string(),
  created_by: z.string(),
  due_date: z.string().nullable().default(null),
  estimate: z.string().nullable().default(null),
  id: z.string(),
  key: z.string(),
  label_ids: z.array(z.string()).default(() => []),
  number: z.number(),
  parent_id: z.string().nullable().default(null),
  priority: z.enum(['none', 'urgent', 'high', 'medium', 'low']),
  progress: ProgressReadSchema,
  sort_order: z.string().nullable().default(null),
  start_date: z.string().nullable().default(null),
  status_id: z.string(),
  team_id: z.string(),
  title: z.string(),
  updated_at: z.string(),
  workspace_id: z.string(),
});

/** The `BoardColumnRead` response shape. */
export const BoardColumnReadSchema = z.looseObject({
  issues: z.array(ViewIssueReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** One board column: a status, the issues in it, and how to read more. */
export const BoardColumnSchema = z.looseObject({
  category: z.enum([
    'backlog',
    'unstarted',
    'started',
    'completed',
    'cancelled',
  ]),
  color: z.string().nullable().default(null),
  icon: z.string().nullable().default(null),
  issues: z.array(ViewIssueReadSchema).default(() => []),
  name: z.string(),
  next_cursor: z.string().nullable().default(null),
  position: z.number(),
  status_id: z.string(),
  total: z.number().default(0),
});

/** A whole board: one column per status of the team, in position order. */
export const BoardReadSchema = z.looseObject({
  columns: z.array(BoardColumnSchema).default(() => []),
  team_id: z.string(),
});

/** One Slack or Discord channel a team, or the whole workspace, posts its notifications to. */
export const ChannelReadSchema = z.looseObject({
  channel_id: z.string(),
  created_at: z.string(),
  created_by: z.string(),
  disabled_at: z.string().nullable().default(null),
  disabled_reason: z.string().nullable().default(null),
  discord_channel_id: z.string().default(''),
  enabled: z.boolean(),
  events: z.array(
    z.enum([
      'issue_created',
      'issue_status_changed',
      'issue_completed',
      'issue_assigned',
      'comment_created',
      'project_update_posted',
      'project_update_due',
      'standup_digest',
      'initiative_update_posted',
      'cycle_started',
      'cycle_completed',
    ])
  ),
  label: z.string(),
  last_delivery_at: z.string().nullable().default(null),
  last_status: z.number().nullable().default(null),
  provider: z.enum(['slack', 'discord']),
  scope: z.enum(['team', 'workspace']).default('team'),
  slack_channel_id: z.string().default(''),
  team_id: z.string(),
  team_ids: z.array(z.string()).default(() => []),
  transport: z.enum(['webhook', 'slack_app', 'discord_app']).default('webhook'),
  updated_at: z.string(),
  url_hint: z.string(),
});

/** What a test message got back: whether it landed, the status, and a bounded error. */
export const ChannelTestReadSchema = z.looseObject({
  delivered: z.boolean(),
  error: z.string().nullable().default(null),
  status_code: z.number(),
});

/** Who wrote a comment, denormalised onto the response. */
export const AuthorReadSchema = z.looseObject({
  avatar_url: z.string().nullable().default(null),
  display_name: z.string().default(''),
  email: z.string().default(''),
  kind: z.enum(['user', 'app']).default('user'),
  user_id: z.string(),
});

/** The passage of the issue description, or of the document, a root comment is pinned to. */
export const CommentAnchorSchema = z.looseObject({
  prefix: z.string().default(''),
  quote: z.string(),
  suffix: z.string().default(''),
});

/** Where a root comment's thread is mirrored on GitHub. */
export const GithubThreadSchema = z.looseObject({
  comment_url: z.string().default(''),
  full_name: z.string(),
  kind: z.enum(['pull_request', 'issue']).default('pull_request'),
  number: z.number(),
  private: z.boolean().default(true),
  repository_id: z.string(),
  synced_at: z.string(),
  synced_by: z.string(),
  target_url: z.string().default(''),
});

/** One emoji's reactions on one target. */
export const ReactionGroupReadSchema = z.looseObject({
  count: z.number(),
  emoji: z.string(),
  reacted: z.boolean().default(false),
  user_ids: z.array(z.string()).default(() => []),
});

/** The Slack thread a root comment's thread is synced with. */
export const SlackThreadSchema = z.looseObject({
  channel_id: z.string(),
  permalink: z.string().default(''),
  slack_team_id: z.string(),
  synced_at: z.string(),
  synced_by: z.string(),
  thread_ts: z.string(),
});

/** Who marked a root comment's thread resolved, and when. */
export const ThreadResolutionSchema = z.looseObject({
  resolved_at: z.string(),
  resolved_by: z.string(),
});

/** One comment as the API returns it. */
export const CommentReadSchema = z.looseObject({
  anchor: CommentAnchorSchema.nullable().default(null),
  attachments: z.array(AttachmentReadSchema).default(() => []),
  author: AuthorReadSchema,
  author_id: z.string(),
  body: z.string(),
  comment_id: z.string(),
  created_at: z.string(),
  document_id: z.string().nullable().default(null),
  edited_at: z.string().nullable().default(null),
  github_thread: GithubThreadSchema.nullable().default(null),
  issue_id: z.string(),
  mentions: z.array(z.string()).default(() => []),
  parent_comment_id: z.string().nullable().default(null),
  reactions: z.array(ReactionGroupReadSchema).default(() => []),
  reply_count: z.number().default(0),
  resolution: ThreadResolutionSchema.nullable().default(null),
  slack_thread: SlackThreadSchema.nullable().default(null),
  source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  team_id: z.string(),
  workspace_id: z.string(),
});

/** The `CommentListRead` response shape. */
export const CommentListReadSchema = z.looseObject({
  comments: z.array(CommentReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** One workspace a client was authorized in, and what it may do there. */
export const ConnectedAppWorkspaceReadSchema = z.looseObject({
  authorized_at: z.string().nullable().default(null),
  id: z.string(),
  last_used_at: z.string().nullable().default(null),
  name: z.string(),
  new_scopes: z.array(z.string()).default(() => []),
  scopes: z.array(z.string()),
});

/** One client the caller authorized, across every workspace they granted it. */
export const ConnectedAppReadSchema = z.looseObject({
  client_id: z.string(),
  client_name: z.string(),
  first_authorized_at: z.string().nullable().default(null),
  last_used_at: z.string().nullable().default(null),
  new_scopes: z.array(z.string()).default(() => []),
  scopes: z.array(z.string()),
  workspaces: z.array(ConnectedAppWorkspaceReadSchema),
});

/** The caller's connected apps, most recently used first. */
export const ConnectedAppListReadSchema = z.looseObject({
  apps: z.array(ConnectedAppReadSchema),
});

/** The new App as the admin may see it, and where to finish its setup. */
export const CreatedAppSchema = z.looseObject({
  badge_color: z.string(),
  id: z.number(),
  logo_path: z.string(),
  settings_url: z.string(),
  slug: z.string(),
});

/** Where one pull request sits in a stack of the issue's pull requests. */
export const StackReadSchema = z.looseObject({
  ci_state: z.enum(['none', 'pending', 'success', 'failure']),
  position: z.number(),
  pr_state: z.enum(['open', 'draft', 'merged', 'closed']),
  review_state: z.enum(['none', 'pending', 'approved', 'changes_requested']),
  size: z.number(),
  stack_id: z.string(),
});

/** One pull request linked to one issue. */
export const IssueLinkReadSchema = z.looseObject({
  applied_status_id: z.string().nullable().default(null),
  author_login: z.string(),
  base_ref: z.string().default(''),
  ci_state: z.enum(['none', 'pending', 'success', 'failure']).default('none'),
  closes_issue: z.boolean(),
  head_ref: z.string().default(''),
  issue_id: z.string(),
  issue_key: z.string(),
  link_id: z.string(),
  linked_at: z.string(),
  pr_number: z.number(),
  pr_state: z.enum(['open', 'draft', 'merged', 'closed']),
  pr_title: z.string(),
  pr_url: z.string(),
  provider: z.enum(['github', 'gitlab']).default('github'),
  repository_full_name: z.string(),
  review_state: z
    .enum(['none', 'pending', 'approved', 'changes_requested'])
    .default('none'),
  stack: StackReadSchema.nullable().default(null),
  updated_at: z.string(),
});

/** The `CursorPage_IssueLinkRead_` response shape. */
export const CursorPage_IssueLinkRead_Schema = z.looseObject({
  items: z.array(IssueLinkReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** One custom emoji as the picker and the settings page render it. */
export const CustomEmojiReadSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  created_by_name: z.string(),
  name: z.string(),
  shortcode: z.string(),
  url: z.string(),
});

/** Every custom emoji of a workspace, by name. */
export const CustomEmojiListReadSchema = z.looseObject({
  emoji: z.array(CustomEmojiReadSchema),
});

/** One customer status or tier as the API returns it, with how many customers hold it. */
export const CustomerFieldReadSchema = z.looseObject({
  color: z.string().nullable().default(null),
  created_at: z.string(),
  customer_count: z.number().default(0),
  id: z.string(),
  name: z.string(),
  position: z.number(),
  updated_at: z.string(),
});

/** One customer with how many requests this caller can see from it. */
export const CustomerReadSchema = z.looseObject({
  can_delete: z.boolean().default(false),
  can_edit: z.boolean().default(false),
  created_at: z.string(),
  created_by: z.string(),
  customer_id: z.string(),
  domains: z.array(z.string()).default(() => []),
  important_count: z.number().default(0),
  name: z.string(),
  owner_id: z.string().nullable().default(null),
  request_count: z.number().default(0),
  revenue: z.number().nullable().default(null),
  size: z.number().nullable().default(null),
  status: z.string().nullable().default(null),
  status_id: z.string().nullable().default(null),
  status_name: z.string().nullable().default(null),
  tier: z.string().nullable().default(null),
  tier_id: z.string().nullable().default(null),
  updated_at: z.string(),
  workspace_id: z.string(),
});

/** The `CustomerListRead` response shape. */
export const CustomerListReadSchema = z.looseObject({
  customers: z.array(CustomerReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** One request, with the names a list draws beside it. */
export const CustomerRequestReadSchema = z.looseObject({
  author_id: z.string(),
  body: z.string().default(''),
  can_delete: z.boolean().default(false),
  can_edit: z.boolean().default(false),
  created_at: z.string(),
  customer_id: z.string(),
  customer_name: z.string().default(''),
  important: z.boolean().default(false),
  request_id: z.string(),
  source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  target_id: z.string(),
  target_key: z.string().default(''),
  target_kind: z.enum(['issue', 'project']),
  target_title: z.string().default(''),
  updated_at: z.string().nullable().default(null),
  workspace_id: z.string(),
});

/** The `CustomerRequestListRead` response shape. */
export const CustomerRequestListReadSchema = z.looseObject({
  next_cursor: z.string().nullable().default(null),
  requests: z.array(CustomerRequestReadSchema),
});

/** The workspace's customer statuses by position. */
export const CustomerStatusListReadSchema = z.looseObject({
  statuses: z.array(CustomerFieldReadSchema),
});

/** The workspace's customer tiers by position. */
export const CustomerTierListReadSchema = z.looseObject({
  tiers: z.array(CustomerFieldReadSchema),
});

/** The caller's cycle calendar feed for one team. */
export const CycleCalendarFeedReadSchema = z.looseObject({
  active: z.boolean(),
  created_at: z.string().nullable().default(null),
  team_id: z.string(),
  url: z.string().nullable().default(null),
});

/** One day of a cycle's burn-up, in issues and in estimate points. */
export const CycleHistoryPointSchema = z.looseObject({
  completed: z.number(),
  completed_points: z.number(),
  date: z.string(),
  scope: z.number(),
  scope_points: z.number(),
  started: z.number(),
  started_points: z.number(),
});

/** A cycle's daily scope history, first day to today or its end. */
export const CycleHistoryReadSchema = z.looseObject({
  cycle_id: z.string(),
  days: z.array(CycleHistoryPointSchema),
  end_date: z.string(),
  start_date: z.string(),
  status: z.enum(['upcoming', 'active', 'completed', 'cancelled']),
  team_id: z.string(),
  today: z.string(),
});

/** What cycle closes moved into and out of one cycle, in issues and in points. */
export const CarryOverReadSchema = z.looseObject({
  carried_in: z.number().default(0),
  carried_in_issue_ids: z.array(z.string()).default(() => []),
  carried_in_points: z.number().default(0),
  carried_in_unestimated: z.number().default(0),
  carried_out: z.number().default(0),
  carried_out_issue_ids: z.array(z.string()).default(() => []),
  carried_out_points: z.number().default(0),
  carried_out_unestimated: z.number().default(0),
});

/** One planning row's issue counts as the API returns them. */
export const CountsReadSchema = z.looseObject({
  cancelled: z.number().default(0),
  done: z.number().default(0),
  in_progress: z.number().default(0),
  todo: z.number().default(0),
  total: z.number().default(0),
});

/** One cycle as the API returns it, with its status derived from its dates. */
export const CycleReadSchema = z.looseObject({
  cancelled: z.boolean(),
  carry: CarryOverReadSchema.default(() => CarryOverReadSchema.parse({})),
  counts: CountsReadSchema,
  created_at: z.string(),
  created_by: z.string(),
  cycle_id: z.string(),
  end_date: z.string(),
  gap_before_days: z.number().nullable().default(null),
  goal: z.string().nullable().default(null),
  name: z.string(),
  number: z.number().nullable().default(null),
  points: CountsReadSchema.default(() => CountsReadSchema.parse({})),
  start_date: z.string(),
  status: z.enum(['upcoming', 'active', 'completed', 'cancelled']),
  team_id: z.string(),
  unestimated: CountsReadSchema.default(() => CountsReadSchema.parse({})),
  updated_at: z.string(),
  workspace_id: z.string(),
});

/** The `CycleListRead` response shape. */
export const CycleListReadSchema = z.looseObject({
  cycles: z.array(CycleReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** A team's automatic cycle settings as the API returns them. */
export const CycleSettingsReadSchema = z.looseObject({
  auto_add_completed: z.boolean(),
  auto_add_started: z.boolean(),
  cooldown_weeks: z.number(),
  duration_weeks: z.number(),
  enabled: z.boolean(),
  move_unfinished: z.boolean(),
  start_weekday: z.number(),
  team_id: z.string(),
  upcoming_count: z.number(),
  updated_at: z.string().nullable().default(null),
});

/** A team's cycle settings as a save returns them, with what a lower upcoming count removed. */
export const CycleSettingsSavedSchema = z.looseObject({
  auto_add_completed: z.boolean(),
  auto_add_started: z.boolean(),
  cooldown_weeks: z.number(),
  duration_weeks: z.number(),
  enabled: z.boolean(),
  kept_cycles: z.number().default(0),
  move_unfinished: z.boolean(),
  removed_cycles: z.number().default(0),
  start_weekday: z.number(),
  team_id: z.string(),
  upcoming_count: z.number(),
  updated_at: z.string().nullable().default(null),
});

/** What starting a cycle today changed. */
export const CycleStartTodayReadSchema = z.looseObject({
  cycle: CycleReadSchema,
  ended: CycleReadSchema.nullable().default(null),
  moved_issues: z.number().default(0),
});

/** One widget as the API answers it. */
export const WidgetReadSchema = z.looseObject({
  filter: z.record(z.string(), z.unknown()).default(() => ({})),
  group_by: z.enum([
    'status',
    'status_category',
    'assignee',
    'creator',
    'priority',
    'label',
    'project',
    'cycle',
    'estimate',
    'team',
  ]),
  include_sub_teams: z.boolean().default(false),
  kind: z.enum(['chart', 'table', 'metric']),
  measure: z.enum([
    'count',
    'points',
    'cycle_time',
    'lead_time',
    'triage_time',
    'issue_age',
  ]),
  segment_by: z
    .enum([
      'status',
      'status_category',
      'assignee',
      'creator',
      'priority',
      'label',
      'project',
      'cycle',
      'estimate',
      'team',
    ])
    .nullable()
    .default(null),
  size: z.enum(['half', 'full']),
  source: z.enum(['workspace', 'team', 'view']),
  team_id: z.string().nullable().default(null),
  title: z.string().nullable().default(null),
  view_id: z.string().nullable().default(null),
  widget_id: z.string(),
});

/** One dashboard as the API answers it, with whether the caller may change it. */
export const DashboardReadSchema = z.looseObject({
  can_edit: z.boolean().default(false),
  created_at: z.string(),
  description: z.string().nullable().default(null),
  filter: z.record(z.string(), z.unknown()).default(() => ({})),
  icon: z.string().nullable().default(null),
  id: z.string(),
  name: z.string(),
  owner_id: z.string(),
  scope: z.enum(['personal', 'team', 'workspace']),
  team_id: z.string().nullable().default(null),
  updated_at: z.string(),
  widgets: z.array(WidgetReadSchema).default(() => []),
});

/** The dashboards a caller may read, personal ones first, then team and workspace ones. */
export const DashboardListSchema = z.looseObject({
  dashboards: z.array(DashboardReadSchema),
});

/** Who asked for an issue Slack or email intake filed, shown even when they hold no seat. */
export const IssueRequesterReadSchema = z.looseObject({
  avatar_url: z.string().nullable().default(null),
  external_id: z.string().nullable().default(null),
  handle: z.string().nullable().default(null),
  masked_email: z.string().nullable().default(null),
  name: z.string().default(''),
  source: z.enum(['slack', 'email']),
  user_id: z.string().nullable().default(null),
});

/** One linked pull request as an issue row's chip shows it. */
export const PullRequestSummaryEntryReadSchema = z.looseObject({
  ci_state: z.enum(['none', 'pending', 'success', 'failure']),
  number: z.number(),
  repository_full_name: z.string(),
  review_state: z.enum(['none', 'pending', 'approved', 'changes_requested']),
  state: z.enum(['open', 'closed', 'merged', 'draft']),
  title: z.string(),
  url: z.string(),
});

/** The pull requests linked to an issue, most advanced first, with the full count. */
export const PullRequestSummaryReadSchema = z.looseObject({
  count: z.number(),
  pull_requests: z.array(PullRequestSummaryEntryReadSchema),
});

/** One issue as the API returns it. */
export const IssueReadSchema = z.looseObject({
  archived_at: z.string().nullable().default(null),
  assignee_id: z.string().nullable().default(null),
  blocked_by_open_count: z.number().default(0),
  blocking_count: z.number().default(0),
  body: z.string().nullable().default(null),
  body_version: z.string().default(''),
  cancelled_at: z.string().nullable().default(null),
  completed_at: z.string().nullable().default(null),
  created_at: z.string(),
  created_by: z.string(),
  cycle_added_at: z.string().nullable().default(null),
  cycle_id: z.string().nullable().default(null),
  delegate_id: z.string().nullable().default(null),
  deleted_at: z.string().nullable().default(null),
  deleted_by: z.string().nullable().default(null),
  due_date: z.string().nullable().default(null),
  estimate: z.string().nullable().default(null),
  external_ref: z.string().nullable().default(null),
  id: z.string(),
  in_triage: z.boolean().default(false),
  key: z.string(),
  label_ids: z.array(z.string()).default(() => []),
  number: z.number(),
  parent_id: z.string().nullable().default(null),
  parent_key: z.string().nullable().default(null),
  parent_title: z.string().nullable().default(null),
  priority: z.enum(['none', 'urgent', 'high', 'medium', 'low']),
  private: z.boolean().default(false),
  progress: ProgressReadSchema,
  project_id: z.string().nullable().default(null),
  project_milestone_id: z.string().nullable().default(null),
  pull_request_summary: PullRequestSummaryReadSchema.nullable().default(null),
  relation_count: z.number().default(0),
  release_held_at: z.string().nullable().default(null),
  release_held_by: z.string().nullable().default(null),
  requester: IssueRequesterReadSchema.nullable().default(null),
  sla_breaches_at: z.string().nullable().default(null),
  sla_calendar: z.enum(['calendar', 'business_days']).default('calendar'),
  sla_paused_at: z.string().nullable().default(null),
  sla_started_at: z.string().nullable().default(null),
  sla_status: z
    .enum(['none', 'on_track', 'at_risk', 'breached'])
    .default('none'),
  sla_timezone: z.string().nullable().default(null),
  snoozed_until: z.string().nullable().default(null),
  sort_order: z.string().nullable().default(null),
  start_date: z.string().nullable().default(null),
  started_at: z.string().nullable().default(null),
  status_changed_at: z.string().nullable().default(null),
  status_id: z.string(),
  team_id: z.string(),
  title: z.string(),
  updated_at: z.string(),
  workspace_id: z.string(),
});

/** One team's trash: its deleted issues, newest number first, and when each is purged. */
export const DeletedIssueListReadSchema = z.looseObject({
  issues: z.array(IssueReadSchema).default(() => []),
  retention_days: z.number(),
});

/** One Discord text or announcement channel the bot can post to. */
export const DiscordChannelReadSchema = z.looseObject({
  id: z.string(),
  name: z.string(),
});

/** Whether this environment has a Discord App and whether this workspace installed it. */
export const DiscordConnectionReadSchema = z.looseObject({
  configured: z.boolean(),
  guild_id: z.string().nullable().default(null),
  guild_name: z.string().nullable().default(null),
  installed: z.boolean(),
  installed_at: z.string().nullable().default(null),
  installed_by: z.string().nullable().default(null),
});

/** Where to send a workspace admin to add the Discord App, and when that link stops working. */
export const DiscordInstallUrlReadSchema = z.looseObject({
  expires_at: z.string(),
  url: z.string(),
});

/** Whether the caller's personal notifications reach their Discord direct messages. */
export const DiscordLinkReadSchema = z.looseObject({
  available: z.boolean(),
  configured: z.boolean(),
  discord_user_id: z.string().nullable().default(null),
  guild_name: z.string().nullable().default(null),
  linked: z.boolean().default(false),
  linked_at: z.string().nullable().default(null),
  problem: z.string().nullable().default(null),
});

/** Where to send the caller to link their Discord account, and when that link stops working. */
export const DiscordLinkUrlReadSchema = z.looseObject({
  expires_at: z.string(),
  url: z.string(),
});

/** One document without its body, as a listing answers it. */
export const DocumentSummaryReadSchema = z.looseObject({
  author_id: z.string(),
  can_delete: z.boolean().default(false),
  can_edit: z.boolean().default(false),
  created_at: z.string(),
  document_id: z.string(),
  icon: z.string().nullable().default(null),
  parent_id: z.string(),
  parent_kind: z.enum(['project', 'initiative', 'team']),
  parent_name: z.string().default(''),
  source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  title: z.string(),
  updated_at: z.string(),
  updated_by: z.string(),
  workspace_id: z.string(),
});

/** The `DocumentListRead` response shape. */
export const DocumentListReadSchema = z.looseObject({
  documents: z.array(DocumentSummaryReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** One issue a document mentions, as its key was written. */
export const DocumentMentionReadSchema = z.looseObject({
  issue_id: z.string(),
  key: z.string(),
  team_id: z.string(),
});

/** One document with its Markdown and the issues it mentions that this caller can see. */
export const DocumentReadSchema = z.looseObject({
  author_id: z.string(),
  body: z.string(),
  body_version: z.string().default(''),
  can_delete: z.boolean().default(false),
  can_edit: z.boolean().default(false),
  created_at: z.string(),
  document_id: z.string(),
  icon: z.string().nullable().default(null),
  mentions: z.array(DocumentMentionReadSchema).default(() => []),
  parent_id: z.string(),
  parent_kind: z.enum(['project', 'initiative', 'team']),
  parent_name: z.string().default(''),
  source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  title: z.string(),
  updated_at: z.string(),
  updated_by: z.string(),
  workspace_id: z.string(),
});

/** One choice of a form's select field, and the label and priority choosing it puts on the issue. */
export const FormOptionBlueprintSchema = z.looseObject({
  label_id: z.string().nullable().default(null),
  priority: z
    .enum(['none', 'urgent', 'high', 'medium', 'low'])
    .nullable()
    .default(null),
  value: z.string(),
});

/** One question a form template asks: short or long text, a select of options, or a checkbox. */
export const FormFieldBlueprintSchema = z.looseObject({
  description: z.string().nullable().default(null),
  key: z.string(),
  label: z.string(),
  options: z.array(FormOptionBlueprintSchema).default(() => []),
  required: z.boolean().default(false),
  type: z.enum(['short_text', 'long_text', 'select', 'checkbox']),
});

/** One issue a project template adds, or one sub-issue an issue template adds under the new issue. */
export const IssueBlueprintSchema = z.looseObject({
  assignee_id: z.string().nullable().default(null),
  body: z.string().nullable().default(null),
  estimate: z.string().nullable().default(null),
  key: z.string(),
  label_ids: z.array(z.string()).default(() => []),
  milestone_key: z.string().nullable().default(null),
  parent_key: z.string().nullable().default(null),
  priority: z
    .enum(['none', 'urgent', 'high', 'medium', 'low'])
    .nullable()
    .default(null),
  status_id: z.string().nullable().default(null),
  title: z.string(),
});

/** One milestone a project template adds, its target date as days after the creation date. */
export const MilestoneBlueprintSchema = z.looseObject({
  description: z.string().nullable().default(null),
  key: z.string(),
  name: z.string(),
  target_offset_days: z.number().nullable().default(null),
});

/** What a project template fills: the project's fields, its milestones and its issues. */
export const ProjectBlueprintSchema = z.looseObject({
  color: z.string().nullable().default(null),
  description: z.string().nullable().default(null),
  icon: z
    .enum([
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
    ])
    .nullable()
    .default(null),
  issues: z.array(IssueBlueprintSchema).default(() => []),
  lead_id: z.string().nullable().default(null),
  member_ids: z.array(z.string()).default(() => []),
  milestones: z.array(MilestoneBlueprintSchema).default(() => []),
  priority: z
    .enum(['none', 'urgent', 'high', 'medium', 'low'])
    .nullable()
    .default(null),
  start_offset_days: z.number().nullable().default(null),
  status: z
    .enum([
      'backlog',
      'planned',
      'in_progress',
      'paused',
      'completed',
      'canceled',
    ])
    .nullable()
    .default(null),
  target_offset_days: z.number().nullable().default(null),
});

/** One template as the API returns it. */
export const TemplateReadSchema = z.looseObject({
  assignee_id: z.string().nullable().default(null),
  body: z.string().nullable().default(null),
  created_at: z.string(),
  created_by: z.string().nullable().default(null),
  cycle_id: z.string().nullable().default(null),
  estimate: z.string().nullable().default(null),
  form_fields: z.array(FormFieldBlueprintSchema).default(() => []),
  id: z.string(),
  in_slack: z.boolean().default(false),
  kind: z.enum(['issue', 'project', 'document']).default('issue'),
  label_ids: z.array(z.string()).default(() => []),
  name: z.string(),
  position: z.number().default(0),
  priority: z
    .enum(['none', 'urgent', 'high', 'medium', 'low'])
    .nullable()
    .default(null),
  project: ProjectBlueprintSchema.nullable().default(null),
  project_id: z.string().nullable().default(null),
  project_milestone_id: z.string().nullable().default(null),
  scope: z.enum(['team', 'parent', 'workspace']).default('team'),
  status_id: z.string().nullable().default(null),
  sub_issues: z.array(IssueBlueprintSchema).default(() => []),
  team_id: z.string().nullable().default(null),
  title: z.string().nullable().default(null),
  updated_at: z.string(),
});

/** The document templates a project or initiative offers, and the ones its composers open with. */
export const DocumentTemplateListReadSchema = z.looseObject({
  default_document_template_id: z.string().nullable().default(null),
  default_update_template_id: z.string().nullable().default(null),
  templates: z.array(TemplateReadSchema),
});

/** An earlier title and body of a document, as it stood at the end of one edit session. */
export const DocumentVersionReadSchema = z.looseObject({
  body: z.string(),
  document_id: z.string(),
  edited_at: z.string(),
  edited_by: z.string(),
  title: z.string(),
  version_id: z.string(),
});

/** The `DocumentVersionListRead` response shape. */
export const DocumentVersionListReadSchema = z.looseObject({
  next_cursor: z.string().nullable().default(null),
  versions: z.array(DocumentVersionReadSchema),
});

/** A presigned GET and when it stops working. */
export const DownloadReadSchema = z.looseObject({
  expires_at: z.string(),
  url: z.string(),
});

/** One of the caller's comment drafts, with what it sits on as a listing names it. */
export const DraftReadSchema = z.looseObject({
  body: z.string(),
  created_at: z.string(),
  document_id: z.string().nullable().default(null),
  document_title: z.string().nullable().default(null),
  initiative_id: z.string().nullable().default(null),
  issue_id: z.string().nullable().default(null),
  issue_key: z.string().nullable().default(null),
  issue_title: z.string().nullable().default(null),
  parent_comment_id: z.string().nullable().default(null),
  parent_kind: z
    .enum(['issue', 'document', 'project_update', 'initiative_update'])
    .default('issue'),
  project_id: z.string().nullable().default(null),
  team_id: z.string().nullable().default(null),
  update_id: z.string().nullable().default(null),
  updated_at: z.string(),
});

/** The caller's drafts, newest saved first. */
export const DraftListReadSchema = z.looseObject({
  drafts: z.array(DraftReadSchema),
});

/** One live create by email address, of the team itself or of one of its templates. */
export const EmailIntakeReadSchema = z.looseObject({
  address: z.string(),
  created_at: z.string(),
  enabled_by: z.string(),
  team_id: z.string(),
  template_id: z.string().nullable().default(null),
  updated_at: z.string(),
});

/** A team's create by email addresses. */
export const EmailIntakeListSchema = z.looseObject({
  addresses: z.array(EmailIntakeReadSchema),
  available: z.boolean(),
  team_id: z.string(),
});

/** One of the caller's favorite folders, `position` counting from 0 at the top. */
export const FavoriteFolderReadSchema = z.looseObject({
  folder_id: z.string(),
  name: z.string(),
  position: z.number(),
});

/** One workflow status as the API returns it, `null` color and icon meaning the default. */
export const StatusReadSchema = z.looseObject({
  category: z.enum([
    'backlog',
    'unstarted',
    'started',
    'completed',
    'cancelled',
  ]),
  color: z
    .enum([
      'gray',
      'red',
      'orange',
      'amber',
      'yellow',
      'lime',
      'green',
      'teal',
      'cyan',
      'blue',
      'indigo',
      'violet',
      'purple',
      'pink',
    ])
    .nullable()
    .default(null),
  description: z.string().nullable().default(null),
  hidden: z.boolean().default(false),
  icon: z
    .enum([
      'dashed',
      'dotted',
      'question',
      'circle',
      'circle_dot',
      'progress',
      'quarter',
      'half',
      'three_quarters',
      'paused',
      'blocked',
      'check',
      'check_outline',
      'cross',
      'cross_outline',
      'duplicate',
    ])
    .nullable()
    .default(null),
  id: z.string(),
  inherited_description: z.string().nullable().default(null),
  inherited_name: z.string().nullable().default(null),
  name: z.string(),
  position: z.number(),
  scope: z.enum(['team', 'parent', 'workspace']).default('team'),
});

/** One favorite as the sidebar draws it. */
export const FavoriteReadSchema = z.looseObject({
  color: z.string().nullable().default(null),
  folder_id: z.string().nullable().default(null),
  icon: z.string().nullable().default(null),
  issue_key: z.string().nullable().default(null),
  kind: z.enum([
    'issue',
    'project',
    'cycle',
    'view',
    'team',
    'document',
    'initiative',
  ]),
  parent_id: z.string().nullable().default(null),
  parent_kind: z.string().nullable().default(null),
  status: StatusReadSchema.nullable().default(null),
  target_id: z.string(),
  team_id: z.string().nullable().default(null),
  team_key_prefix: z.string().nullable().default(null),
  title: z.string(),
});

/** The caller's favorites in their order, each one they can still read, and their folders in theirs. */
export const FavoriteListReadSchema = z.looseObject({
  favorites: z.array(FavoriteReadSchema),
  folders: z.array(FavoriteFolderReadSchema).default(() => []),
});

/** Whether this environment can create an App, and whether it already has one. */
export const GitHubAppStatusSchema = z.looseObject({
  app_name: z.string(),
  configured: z.boolean(),
  organization: z.string(),
  secret_available: z.boolean(),
});

/** One repository the workspace's installed GitHub App covers, to import the Issues of. */
export const GitHubImportRepositoryReadSchema = z.looseObject({
  full_name: z.string(),
  private: z.boolean(),
  repository_id: z.string(),
  team_id: z.string().nullable().default(null),
});

/** Every repository the installation covers, by name; empty when the App is not installed or is suspended. */
export const GitHubImportRepositoryListReadSchema = z.looseObject({
  items: z.array(GitHubImportRepositoryReadSchema),
});

/** One root comment's thread sync, empty once it is unsynced. */
export const GithubThreadReadSchema = z.looseObject({
  comment_id: z.string(),
  github_thread: GithubThreadSchema.nullable().default(null),
  issue_id: z.string(),
});

/** A pull request or GitHub issue one of an issue's comment threads may be synced to. */
export const GithubThreadTargetReadSchema = z.looseObject({
  full_name: z.string(),
  kind: z.enum(['pull_request', 'issue']),
  number: z.number(),
  private: z.boolean(),
  ref: z.string(),
  repository_id: z.string(),
  title: z.string(),
  url: z.string(),
});

/** A connection just made or whose webhook secret was just replaced, with that secret shown once. */
export const GitlabConnectionCreatedSchema = z.looseObject({
  connected_at: z.string(),
  connected_by: z.string(),
  connection_id: z.string(),
  instance_url: z.string(),
  scope_id: z.string(),
  scope_kind: z.enum(['group', 'project']),
  scope_name: z.string(),
  scope_path: z.string(),
  secret_rotated_at: z.string().nullable().default(null),
  token_hint: z.string(),
  web_url: z.string(),
  webhook_secret: z.string(),
  webhook_url: z.string(),
});

/** One GitLab group or project this workspace receives merge request events from. */
export const GitlabConnectionReadSchema = z.looseObject({
  connected_at: z.string(),
  connected_by: z.string(),
  connection_id: z.string(),
  instance_url: z.string(),
  scope_id: z.string(),
  scope_kind: z.enum(['group', 'project']),
  scope_name: z.string(),
  scope_path: z.string(),
  secret_rotated_at: z.string().nullable().default(null),
  token_hint: z.string(),
  web_url: z.string(),
  webhook_url: z.string(),
});

/** Whether GitLab can be connected in this environment, and this workspace's connections. */
export const GitlabConnectionsReadSchema = z.looseObject({
  configured: z.boolean(),
  connections: z.array(GitlabConnectionReadSchema),
});

/** One assigned issue that needs attention, with every reason that applies. */
export const HomeAttentionItemSchema = z.looseObject({
  issue: IssueReadSchema,
  reasons: z.array(
    z.enum(['overdue', 'due_soon', 'sla_breached', 'sla_at_risk', 'blocked'])
  ),
});

/** The caller's open assigned work, split into what needs attention, what is started and what is next. */
export const HomeFocusReadSchema = z.looseObject({
  attention: z.array(HomeAttentionItemSchema).default(() => []),
  attention_count: z.number(),
  in_progress: z.array(IssueReadSchema).default(() => []),
  in_progress_count: z.number(),
  open_count: z.number(),
  truncated: z.boolean().default(false),
  up_next: z.array(IssueReadSchema).default(() => []),
  up_next_count: z.number(),
});

/** One inbox row as the API returns it. */
export const NotificationReadSchema = z.looseObject({
  actor_id: z.string(),
  actor_name: z.string(),
  comment_id: z.string().nullable().default(null),
  created_at: z.string(),
  document_id: z.string().nullable().default(null),
  document_title: z.string().nullable().default(null),
  due_state: z.enum(['due', 'overdue']).nullable().default(null),
  expires_at: z.number(),
  initiative_id: z.string().nullable().default(null),
  initiative_name: z.string().nullable().default(null),
  issue_id: z.string(),
  issue_key: z.string(),
  issue_title: z.string(),
  kind: z.enum([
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
    'app_approval_requested',
    'app_approval_decided',
    'download_limit_near',
  ]),
  new_value: z.string().nullable().default(null),
  notification_id: z.string(),
  project_id: z.string().nullable().default(null),
  project_name: z.string().nullable().default(null),
  project_update_id: z.string().nullable().default(null),
  snoozed_until: z.string().nullable().default(null),
  source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  standup_date: z.string().nullable().default(null),
  summary: z.string().default(''),
  team_id: z.string(),
  unread: z.boolean(),
  url: z.string().nullable().default(null),
  workspace_id: z.string(),
});

/** The caller's unread count, capped like the inbox badge, and the newest unread rows. */
export const HomeInboxReadSchema = z.looseObject({
  items: z.array(NotificationReadSchema).default(() => []),
  unread_count: z.number(),
});

/** One open or draft pull request linked to an issue assigned to the caller, and that issue. */
export const HomePullRequestItemSchema = z.looseObject({
  issue: IssueReadSchema,
  pull_request: PullRequestSummaryEntryReadSchema,
});

/** Everything the workspace home draws, read in one request. */
export const HomeReadSchema = z.looseObject({
  focus: HomeFocusReadSchema,
  generated_at: z.string(),
  inbox: HomeInboxReadSchema,
  pull_requests: z.array(HomePullRequestItemSchema).default(() => []),
  today: z.string(),
});

/** The signed PUT for one icon and the headers it must be sent with. */
export const IconUploadReadSchema = z.looseObject({
  expires_at: z.string(),
  headers: z.record(z.string(), z.string()),
  max_bytes: z.number(),
  upload_id: z.string(),
  url: z.string(),
});

/** How many notifications a bulk delete removed. */
export const InboxClearResultSchema = z.looseObject({
  deleted: z.number().default(0),
});

/** The unread badge, counted from the sparse index and capped. */
export const InboxCountReadSchema = z.looseObject({
  badge: z.number().default(0),
  badge_is_lower_bound: z.boolean().default(false),
  other_unread: z.number().default(0),
  other_unread_is_lower_bound: z.boolean().default(false),
  priority_inbox: z.boolean().default(true),
  priority_unread: z.number().default(0),
  priority_unread_is_lower_bound: z.boolean().default(false),
  unread: z.number().default(0),
  unread_is_lower_bound: z.boolean().default(false),
});

/** The `InboxListRead` response shape. */
export const InboxListReadSchema = z.looseObject({
  next_cursor: z.string().nullable().default(null),
  notifications: z.array(NotificationReadSchema),
});

/** How many notifications a mark-read actually moved. */
export const InboxReadResultSchema = z.looseObject({
  updated: z.number().default(0),
});

/** How many of an initiative's visible projects report each health. */
export const HealthBreakdownReadSchema = z.looseObject({
  at_risk: z.number().default(0),
  none: z.number().default(0),
  off_track: z.number().default(0),
  on_track: z.number().default(0),
});

/** An initiative named by id and name, enough to draw a breadcrumb or a link. */
export const InitiativeRefReadSchema = z.looseObject({
  initiative_id: z.string(),
  name: z.string(),
});

/** One initiative as the API returns it, rolled up from the projects the caller can see. */
export const InitiativeReadSchema = z.looseObject({
  ancestors: z.array(InitiativeRefReadSchema).default(() => []),
  body_version: z.string().default(''),
  counts: CountsReadSchema.default(() => CountsReadSchema.parse({})),
  created_at: z.string(),
  created_by: z.string(),
  description: z.string().nullable().default(null),
  description_updated_at: z.string().nullable().default(null),
  description_updated_by: z.string().nullable().default(null),
  description_updated_by_kind: z.enum(['user', 'app']).nullable().default(null),
  description_updated_source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  health: z.enum(['on_track', 'at_risk', 'off_track']).nullable().default(null),
  initiative_id: z.string(),
  last_update_at: z.string().nullable().default(null),
  measure: z.enum(['points', 'issues']).default('issues'),
  name: z.string(),
  next_update_due_at: z.string().nullable().default(null),
  owner_id: z.string().nullable().default(null),
  parent_initiative_id: z.string().nullable().default(null),
  points: CountsReadSchema.default(() => CountsReadSchema.parse({})),
  progress: CountsReadSchema.default(() => CountsReadSchema.parse({})),
  project_count: z.number().default(0),
  project_health: HealthBreakdownReadSchema.default(() =>
    HealthBreakdownReadSchema.parse({})
  ),
  project_ids: z.array(z.string()).default(() => []),
  rollup_project_ids: z.array(z.string()).default(() => []),
  sort_order: z.string().nullable().default(null),
  start_date: z.string().nullable().default(null),
  start_date_resolution: z
    .enum(['day', 'month', 'quarter', 'half', 'year'])
    .nullable()
    .default(null),
  status: z.enum(['planned', 'active', 'completed']),
  status_counts: z.record(z.string(), z.number()).default(() => ({})),
  sub_initiative_ids: z.array(z.string()).default(() => []),
  target_date: z.string().nullable().default(null),
  target_date_resolution: z
    .enum(['day', 'month', 'quarter', 'half', 'year'])
    .nullable()
    .default(null),
  team_id: z.string().nullable().default(null),
  update_due_state: z
    .enum(['upcoming', 'due', 'overdue'])
    .nullable()
    .default(null),
  update_interval_days: z
    .union([z.literal(0), z.literal(7), z.literal(14), z.literal(30)])
    .default(7),
  update_interval_inherited: z.boolean().default(true),
  updated_at: z.string(),
  workspace_id: z.string(),
});

/** The `InitiativeListRead` response shape. */
export const InitiativeListReadSchema = z.looseObject({
  initiatives: z.array(InitiativeReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** One day of an initiative's progress graph, in the series' measure. */
export const InitiativeProgressPointReadSchema = z.looseObject({
  completed: z.number(),
  date: z.string(),
  scope: z.number(),
  started: z.number(),
});

/** An initiative's scope, started and completed work per day, across its whole subtree. */
export const InitiativeProgressReadSchema = z.looseObject({
  days: z.array(InitiativeProgressPointReadSchema).default(() => []),
  end_date: z.string(),
  initiative_id: z.string(),
  measure: z.enum(['points', 'issues']).default('issues'),
  start_date: z.string(),
});

/** Where an initiative stood when an update was posted, as the API returns it. */
export const InitiativeUpdateSnapshotReadSchema = z.looseObject({
  health: z.enum(['on_track', 'at_risk', 'off_track']).nullable().default(null),
  owner_id: z.string().nullable().default(null),
  owner_name: z.string().nullable().default(null),
  project_count: z.number().default(0),
  projects_by_health: z.record(z.string(), z.number()).default(() => ({})),
  projects_by_status: z.record(z.string(), z.number()).default(() => ({})),
  status: z.enum(['planned', 'active', 'completed']).nullable().default(null),
  target_date: z.string().nullable().default(null),
  target_date_resolution: z
    .enum(['day', 'month', 'quarter', 'half', 'year'])
    .nullable()
    .default(null),
});

/** Another update posted on the same project or initiative close to the one just created. */
export const RecentUpdateReadSchema = z.looseObject({
  author_id: z.string(),
  author_name: z.string().nullable().default(null),
  created_at: z.string(),
  health: z.enum(['on_track', 'at_risk', 'off_track']),
  source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  update_id: z.string(),
});

/** One initiative update as the API returns it, with this caller's edit right. */
export const InitiativeUpdateReadSchema = z.looseObject({
  author_id: z.string(),
  body: z.string(),
  can_edit: z.boolean().default(false),
  comment_count: z.number().default(0),
  created_at: z.string(),
  edited_at: z.string().nullable().default(null),
  health: z.enum(['on_track', 'at_risk', 'off_track']),
  hide_details: z.boolean().default(false),
  initiative_id: z.string(),
  previous_snapshot:
    InitiativeUpdateSnapshotReadSchema.nullable().default(null),
  reactions: z.array(ReactionGroupReadSchema).default(() => []),
  recent_updates: z.array(RecentUpdateReadSchema).default(() => []),
  report: z.array(z.string()).default(() => []),
  snapshot: InitiativeUpdateSnapshotReadSchema.nullable().default(null),
  source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  update_id: z.string(),
  updated_at: z.string(),
  workspace_id: z.string(),
});

/** The `InitiativeUpdateListRead` response shape. */
export const InitiativeUpdateListReadSchema = z.looseObject({
  next_cursor: z.string().nullable().default(null),
  updates: z.array(InitiativeUpdateReadSchema),
});

/** Summary statistics of a set of durations, in hours. */
export const InsightDurationsSchema = z.looseObject({
  average: z.number().nullable().default(null),
  count: z.number().default(0),
  maximum: z.number().nullable().default(null),
  minimum: z.number().nullable().default(null),
  p25: z.number().nullable().default(null),
  p50: z.number().nullable().default(null),
  p75: z.number().nullable().default(null),
  p95: z.number().nullable().default(null),
});

/** One bar or bar segment: a value of the dimension and what it measures. */
export const InsightBucketSchema = z.looseObject({
  color: z.string().nullable().default(null),
  durations: InsightDurationsSchema.nullable().default(null),
  issue_count: z.number().default(0),
  key: z.string().nullable().default(null),
  label: z.string(),
  value: z.number().default(0),
});

/** One bar of a breakdown, split by the segment dimension when one was asked for. */
export const InsightGroupSchema = z.looseObject({
  color: z.string().nullable().default(null),
  durations: InsightDurationsSchema.nullable().default(null),
  issue_count: z.number().default(0),
  key: z.string().nullable().default(null),
  label: z.string(),
  segments: z.array(InsightBucketSchema).default(() => []),
  value: z.number().default(0),
});

/** One issue's duration under a time measure, placed in its bucket and segment. */
export const InsightPointSchema = z.looseObject({
  group: z.string().nullable().default(null),
  hours: z.number(),
  issue_id: z.string(),
  key: z.string(),
  segment: z.string().nullable().default(null),
  title: z.string(),
});

/** A breakdown of the issues one scope and filter select, grouped by one dimension. */
export const InsightsReadSchema = z.looseObject({
  durations: InsightDurationsSchema.nullable().default(null),
  group_by: z.enum([
    'status',
    'status_category',
    'assignee',
    'creator',
    'priority',
    'label',
    'project',
    'cycle',
    'estimate',
    'team',
  ]),
  groups: z.array(InsightGroupSchema),
  issue_count: z.number(),
  measure: z.enum([
    'count',
    'points',
    'cycle_time',
    'lead_time',
    'triage_time',
    'issue_age',
  ]),
  points: z.array(InsightPointSchema).default(() => []),
  row_cap: z.number().default(2000),
  segment_by: z
    .enum([
      'status',
      'status_category',
      'assignee',
      'creator',
      'priority',
      'label',
      'project',
      'cycle',
      'estimate',
      'team',
    ])
    .nullable()
    .default(null),
  segment_totals: z.array(InsightBucketSchema).default(() => []),
  team_ids: z.array(z.string()),
  total: z.number(),
  truncated: z.boolean().default(false),
  view_id: z.string().nullable().default(null),
});

/** Where to send a workspace admin to install the GitHub App. */
export const InstallUrlReadSchema = z.looseObject({
  expires_at: z.string(),
  url: z.string(),
});

/** Whether the workspace pushes its labels to every repository the installation can see. */
export const LabelSetReadSchema = z.looseObject({
  enabled: z.boolean().default(false),
  include_public: z.boolean().default(false),
  queued: z.boolean().default(false),
});

/** The GitHub App installation a workspace has, if any. */
export const InstallationReadSchema = z.looseObject({
  account_login: z.string(),
  account_type: z.string(),
  avatar_url: z.string().default(''),
  html_url: z.string(),
  installation_id: z.string(),
  installed_at: z.string(),
  installed_by: z.string(),
  label_set: LabelSetReadSchema.default(() => LabelSetReadSchema.parse({})),
  manage_url: z.string().default(''),
  repository_count: z.number(),
  repository_selection: z.string(),
  suspended: z.boolean().default(false),
});

/** One route as the API returns it. */
export const RouteReadSchema = z.looseObject({
  policy_id: z.string(),
  severities: z.array(z.enum(['critical', 'error', 'warning', 'info'])),
});

/** One integration as the API returns it. The key shows only its display prefix. */
export const IntegrationReadSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  default_policy_id: z.string(),
  integration_id: z.string(),
  key_id: z.string(),
  key_prefix: z.string(),
  name: z.string(),
  routes: z.array(RouteReadSchema),
  team_id: z.string(),
  updated_at: z.string(),
});

/** A team's alert integrations. */
export const IntegrationListReadSchema = z.looseObject({
  integrations: z.array(IntegrationReadSchema),
});

/** An integration with its key's plaintext, shown once when it is minted or rotated. */
export const IntegrationWithSecretSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  default_policy_id: z.string(),
  integration_id: z.string(),
  key_id: z.string(),
  key_prefix: z.string(),
  name: z.string(),
  routes: z.array(RouteReadSchema),
  secret: z.string(),
  team_id: z.string(),
  updated_at: z.string(),
});

/** The 201 body of a created invite, carrying the token exactly once. */
export const InviteCreatedSchema = z.looseObject({
  created_at: z.string(),
  email: z.string(),
  expires_at: z.string(),
  invite_id: z.string(),
  invited_by: z.string(),
  role: z.enum(['admin', 'member', 'guest', 'viewer']),
  token: z.string(),
});

/** The 201 body of an enabled or reset invite link, carrying its token exactly once. */
export const InviteLinkCreatedSchema = z.looseObject({
  created_at: z.string().nullable().default(null),
  created_by: z.string().nullable().default(null),
  enabled: z.boolean(),
  token: z.string(),
});

/** What a signed-in visitor sees before joining through an invite link. */
export const InviteLinkPreviewSchema = z.looseObject({
  already_member: z.boolean(),
  name: z.string(),
  slug: z.string(),
  workspace_id: z.string(),
});

/** Whether the workspace's reusable invite link is on, and who minted the current one. */
export const InviteLinkReadSchema = z.looseObject({
  created_at: z.string().nullable().default(null),
  created_by: z.string().nullable().default(null),
  enabled: z.boolean(),
});

/** One invite as the API returns it, carrying no token. */
export const InviteReadSchema = z.looseObject({
  created_at: z.string(),
  email: z.string(),
  expires_at: z.string(),
  invite_id: z.string(),
  invited_by: z.string(),
  role: z.enum(['admin', 'member', 'guest', 'viewer']),
});

/** The body the invites list route answers with. */
export const InviteListReadSchema = z.looseObject({
  invites: z.array(InviteReadSchema),
});

/** What a bulk patch answers with. */
export const IssueBulkReadSchema = z.looseObject({
  issues: z.array(IssueReadSchema).default(() => []),
  skipped: z.array(z.string()).default(() => []),
});

/** One external link in a project's Resources section as the API returns it. */
export const ProjectLinkReadSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  link_id: z.string(),
  project_id: z.string(),
  sort_order: z.string(),
  title: z.string().nullable().default(null),
  updated_at: z.string(),
  url: z.string(),
  workspace_id: z.string(),
});

/** One dated milestone of a project, as the timeline marks it on the project's lane. */
export const ProjectMilestoneMarkerReadSchema = z.looseObject({
  completed: z.boolean(),
  counts: CountsReadSchema.default(() => CountsReadSchema.parse({})),
  measure: z.enum(['points', 'issues']).default('issues'),
  milestone_id: z.string(),
  name: z.string(),
  progress: CountsReadSchema.default(() => CountsReadSchema.parse({})),
  target_date: z.string(),
});

/** One template issue a project created from a template left out, and why. */
export const SkippedTemplateIssueReadSchema = z.looseObject({
  key: z.string(),
  reason: z.string(),
  title: z.string(),
});

/** One project as the API returns it, with its status stored rather than derived. */
export const ProjectReadSchema = z.looseObject({
  archived_at: z.string().nullable().default(null),
  blocked_by_project_ids: z.array(z.string()).default(() => []),
  blocking_project_ids: z.array(z.string()).default(() => []),
  body_version: z.string().default(''),
  color: z.string().nullable().default(null),
  completed_at: z.string().nullable().default(null),
  counts: CountsReadSchema,
  created_at: z.string(),
  created_by: z.string(),
  customer_important_count: z.number().nullable().default(null),
  customer_request_count: z.number().nullable().default(null),
  customer_revenue: z.number().nullable().default(null),
  description: z.string().nullable().default(null),
  description_updated_at: z.string().nullable().default(null),
  description_updated_by: z.string().nullable().default(null),
  description_updated_by_kind: z.enum(['user', 'app']).nullable().default(null),
  description_updated_source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  health: z.enum(['on_track', 'at_risk', 'off_track']).nullable().default(null),
  icon: z
    .enum([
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
    ])
    .nullable()
    .default(null),
  initiative_id: z.string().nullable().default(null),
  initiative_ids: z.array(z.string()).default(() => []),
  label_ids: z.array(z.string()).default(() => []),
  last_update_at: z.string().nullable().default(null),
  lead_id: z.string().nullable().default(null),
  links: z.array(ProjectLinkReadSchema).nullable().default(null),
  measure: z.enum(['points', 'issues']).default('issues'),
  member_ids: z.array(z.string()).default(() => []),
  milestone_markers: z
    .array(ProjectMilestoneMarkerReadSchema)
    .default(() => []),
  name: z.string(),
  next_update_due_at: z.string().nullable().default(null),
  open_issue_count: z.number().nullable().default(null),
  points: CountsReadSchema.default(() => CountsReadSchema.parse({})),
  priority: z.enum(['none', 'urgent', 'high', 'medium', 'low']).default('none'),
  progress: CountsReadSchema.default(() => CountsReadSchema.parse({})),
  project_id: z.string(),
  skipped_template_issues: z
    .array(SkippedTemplateIssueReadSchema)
    .nullable()
    .default(null),
  slug_id: z.string().default(''),
  sort_order: z.string().nullable().default(null),
  start_date: z.string().nullable().default(null),
  start_date_resolution: z
    .enum(['day', 'month', 'quarter', 'half', 'year'])
    .nullable()
    .default(null),
  status: z.enum([
    'backlog',
    'planned',
    'in_progress',
    'paused',
    'completed',
    'canceled',
  ]),
  status_counts: z.record(z.string(), z.number()).default(() => ({})),
  status_id: z.string().default(''),
  target_date: z.string().nullable().default(null),
  target_date_resolution: z
    .enum(['day', 'month', 'quarter', 'half', 'year'])
    .nullable()
    .default(null),
  team_id: z.string(),
  team_ids: z.array(z.string()),
  update_due_state: z
    .enum(['upcoming', 'due', 'overdue'])
    .nullable()
    .default(null),
  update_interval_days: z
    .union([z.literal(0), z.literal(7), z.literal(14), z.literal(30)])
    .default(7),
  update_interval_inherited: z.boolean().default(true),
  updated_at: z.string(),
  workspace_id: z.string(),
});

/** What converting an issue into a project answers with. */
export const IssueConversionReadSchema = z.looseObject({
  issue: IssueReadSchema,
  moved_issue_ids: z.array(z.string()).default(() => []),
  project: ProjectReadSchema,
});

/** One saved version of an issue's description: the text, who wrote it and when. */
export const IssueDescriptionVersionReadSchema = z.looseObject({
  body: z.string(),
  edited_at: z.string(),
  edited_by: z.string(),
  issue_id: z.string(),
  source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  version_id: z.string(),
});

/** An issue's description versions, newest first, the newest being the current text. */
export const IssueDescriptionVersionListReadSchema = z.looseObject({
  versions: z.array(IssueDescriptionVersionReadSchema),
});

/** One of the caller's new issue drafts, with every field the create dialog held. */
export const IssueDraftReadSchema = z.looseObject({
  answers: z
    .record(z.string(), z.union([z.boolean(), z.string()]))
    .default(() => ({})),
  assignee_id: z.string().nullable().default(null),
  body: z.string(),
  created_at: z.string(),
  cycle_id: z.string().nullable().default(null),
  draft_id: z.string(),
  due_date: z.string().nullable().default(null),
  estimate: z.string().nullable().default(null),
  label_ids: z.array(z.string()).default(() => []),
  parent_id: z.string().nullable().default(null),
  parent_key: z.string().nullable().default(null),
  parent_title: z.string().nullable().default(null),
  priority: z.string().default('none'),
  project_id: z.string().nullable().default(null),
  project_milestone_id: z.string().nullable().default(null),
  start_date: z.string().nullable().default(null),
  status_id: z.string().nullable().default(null),
  sub_issues: z.array(z.string()).default(() => []),
  team_id: z.string(),
  template_body: z.string().default(''),
  template_id: z.string().nullable().default(null),
  template_title: z.string().default(''),
  title: z.string(),
  updated_at: z.string(),
});

/** The caller's new issue drafts, newest saved first, with the most they may keep. */
export const IssueDraftListReadSchema = z.looseObject({
  drafts: z.array(IssueDraftReadSchema),
  limit: z.number(),
});

/** One page of a CSV export. */
export const IssueExportReadSchema = z.looseObject({
  csv: z.string(),
  next_cursor: z.string().nullable().default(null),
  rows: z.number(),
});

/** One Asana project an Asana import reads, the Standupless team it writes into, and how its tasks map. */
export const AsanaProjectMappingReadSchema = z.looseObject({
  create_project: z.boolean(),
  name: z.string(),
  project_gid: z.string(),
  status_field_gid: z.string().nullable().default(null),
  status_field_name: z.string().nullable().default(null),
  statuses: z.record(z.string(), z.string()).default(() => ({})),
  team_id: z.string(),
});

/** One Jira project or JQL filter a Jira import reads, the Standupless team it writes into, and how it maps. */
export const JiraProjectMappingReadSchema = z.looseObject({
  epics_as: z.enum(['projects', 'parents']),
  jql: z.string().nullable().default(null),
  name: z.string(),
  project_key: z.string().nullable().default(null),
  site_url: z.string(),
  statuses: z.record(z.string(), z.string()).default(() => ({})),
  team_id: z.string(),
});

/** One Linear team a Linear import reads and the Standupless team it writes into. */
export const LinearTeamMappingReadSchema = z.looseObject({
  create_statuses: z.boolean().default(false),
  import_templates: z.boolean().default(false),
  linear_key: z.string(),
  linear_team_id: z.string(),
  name: z.string(),
  team_id: z.string(),
});

/** One problem with one row: an error skips the row, a warning drops or replaces one value. */
export const RowProblemReadSchema = z.looseObject({
  field: z.string().nullable().default(null),
  message: z.string(),
  row: z.number(),
  severity: z.enum(['error', 'warning']),
});

/** One team of the source tool an API import reads, such as a Shortcut team, and the team it writes into. */
export const SourceTeamMappingReadSchema = z.looseObject({
  key: z.string(),
  name: z.string(),
  source_id: z.string(),
  team_id: z.string(),
});

/** One import job and how far it has got. */
export const IssueImportReadSchema = z.looseObject({
  asana_projects: z.array(AsanaProjectMappingReadSchema).default(() => []),
  counts: z.record(z.string(), z.number()).default(() => ({})),
  created_at: z.string(),
  created_count: z.number(),
  error: z.string().nullable().default(null),
  file_name: z.string(),
  finished_at: z.string().nullable().default(null),
  github_repository_id: z.string().nullable().default(null),
  import_id: z.string(),
  jira_projects: z.array(JiraProjectMappingReadSchema).default(() => []),
  kind: z
    .enum(['csv', 'linear', 'github', 'shortcut', 'asana', 'jira'])
    .default('csv'),
  labels_created: z.number(),
  linear_teams: z.array(LinearTeamMappingReadSchema).default(() => []),
  linked_count: z.number().default(0),
  phase: z.string().nullable().default(null),
  phase_count: z.number().default(0),
  phase_index: z.number().default(0),
  preset: z.string(),
  problem_count: z.number(),
  problems: z.array(RowProblemReadSchema),
  problems_truncated: z.boolean(),
  processed_rows: z.number(),
  requested_by: z.string(),
  skipped_count: z.number(),
  source_teams: z.array(SourceTeamMappingReadSchema).default(() => []),
  started_at: z.string().nullable().default(null),
  status: z.enum(['queued', 'running', 'completed', 'failed', 'cancelled']),
  team_id: z.string(),
  total_rows: z.number(),
  updated_at: z.string(),
  updated_count: z.number().default(0),
  workspace_id: z.string(),
});

/** A workspace's most recent imports, newest first. */
export const IssueImportListReadSchema = z.looseObject({
  items: z.array(IssueImportReadSchema),
});

/** One row of the dry run as the issue it would become. */
export const ImportRowReadSchema = z.looseObject({
  assignee_id: z.string().nullable().default(null),
  created_at: z.string().nullable().default(null),
  due_date: z.string().nullable().default(null),
  estimate: z.string().nullable().default(null),
  importable: z.boolean(),
  labels: z.array(z.string()),
  parent_row: z.number().nullable().default(null),
  priority: z.string(),
  row: z.number(),
  source_key: z.string().nullable().default(null),
  status_name: z.string(),
  title: z.string(),
});

/** How many importable rows carry one source status, and the status they land in. */
export const StatusMappingReadSchema = z.looseObject({
  count: z.number(),
  source: z.string(),
  status_name: z.string(),
});

/** What an import of a file would do, computed without writing anything. */
export const IssueImportPreviewReadSchema = z.looseObject({
  headers: z.array(z.string()),
  importable_rows: z.number(),
  mapping: z.record(z.string(), z.string().nullable()),
  new_labels: z.array(z.string()),
  parent_links: z.number().default(0),
  problems: z.array(RowProblemReadSchema),
  problems_truncated: z.boolean(),
  rows: z.array(ImportRowReadSchema),
  statuses: z.array(StatusMappingReadSchema),
  total_rows: z.number(),
});

/** The `IssueListRead` response shape. */
export const IssueListReadSchema = z.looseObject({
  issues: z.array(IssueReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** The issues a batch of keys names, each once, leaving out any the caller cannot see. */
export const IssueLookupReadSchema = z.looseObject({
  issues: z.array(IssueReadSchema).default(() => []),
  resolved: z.record(z.string(), z.string()).default(() => ({})),
});

/** One stage a release reached, when, and what reported it. */
export const ReleaseStageReadSchema = z.looseObject({
  actor_id: z.string().nullable().default(null),
  environment: z.string().nullable().default(null),
  name: z.string(),
  reached_at: z.string(),
  source: z.enum([
    'manual',
    'api',
    'github_deployment',
    'github_tag',
    'github_release',
  ]),
  stage_id: z.string(),
  url: z.string().nullable().default(null),
});

/** One release an issue shipped in, as the issue page names it. */
export const IssueReleaseReadSchema = z.looseObject({
  created_at: z.string(),
  current_stage: ReleaseStageReadSchema.nullable().default(null),
  included_in: z.string().nullable().default(null),
  included_in_name: z.string().nullable().default(null),
  name: z.string(),
  release_id: z.string(),
  team_id: z.string(),
});

/** The releases one issue shipped in, newest first. */
export const IssueReleaseListReadSchema = z.looseObject({
  releases: z.array(IssueReleaseReadSchema),
});

/** One pending reminder of the caller's, with the issue it is about as it reads now. */
export const IssueReminderReadSchema = z.looseObject({
  created_at: z.string(),
  issue_id: z.string(),
  issue_key: z.string(),
  issue_title: z.string(),
  remind_at: z.string(),
  team_id: z.string(),
});

/** The caller's pending reminders, soonest first. */
export const IssueReminderListReadSchema = z.looseObject({
  reminders: z.array(IssueReminderReadSchema).default(() => []),
});

/** The issue list route's body: a page, plus the cursor a polling client resumes from. */
export const IssueSyncListReadSchema = z.looseObject({
  focus_sections: z.record(z.string(), z.string()).nullable().default(null),
  group_totals: z.record(z.string(), z.number()).nullable().default(null),
  issues: z.array(IssueReadSchema),
  next_cursor: z.string().nullable().default(null),
  removed_ids: z.array(z.string()).default(() => []),
  resync_required: z.boolean().default(false),
  status_totals: z.record(z.string(), z.number()).nullable().default(null),
  synced_at: z.string().nullable().default(null),
  total: z.number().nullable().default(null),
  total_is_lower_bound: z.boolean().default(false),
});

/** The GitHub issue one issue is synced with. */
export const IssueSyncReadSchema = z.looseObject({
  issue_id: z.string(),
  number: z.number(),
  origin: z.enum(['github', 'standupless']),
  repository_full_name: z.string(),
  synced_at: z.string(),
  url: z.string(),
});

/** Where one Jira status lands. */
export const JiraStatusPlanReadSchema = z.looseObject({
  category: z.string().nullable().default(null),
  source: z.string(),
  status_id: z.string(),
  status_name: z.string(),
});

/** What importing one Jira project or filter would do. */
export const JiraProjectPreviewReadSchema = z.looseObject({
  done_count: z.number(),
  epics_as: z.enum(['projects', 'parents']),
  estimate_field: z.string().nullable().default(null),
  issue_count: z.number(),
  jql: z.string().nullable().default(null),
  name: z.string(),
  project_key: z.string().nullable().default(null),
  sprint_field: z.string().nullable().default(null),
  statuses: z.array(JiraStatusPlanReadSchema),
  team_id: z.string(),
});

/** What a Jira import would do, project by project, read from Jira without writing anything. */
export const JiraImportPreviewReadSchema = z.looseObject({
  projects: z.array(JiraProjectPreviewReadSchema),
  site_url: z.string(),
});

/** One project the account can browse on the Jira site. */
export const JiraProjectReadSchema = z.looseObject({
  archived: z.boolean(),
  id: z.string(),
  key: z.string(),
  name: z.string(),
  project_type: z.string().nullable().default(null),
  team_managed: z.boolean(),
  url: z.string().nullable().default(null),
});

/** Every project the account can browse on the Jira site. */
export const JiraProjectListReadSchema = z.looseObject({
  items: z.array(JiraProjectReadSchema),
  site_url: z.string(),
});

/** A workspace the caller may join through their verified email domain. */
export const JoinableWorkspaceReadSchema = z.looseObject({
  accent_color: z.string().nullable().default(null),
  domain: z.string(),
  icon_url: z.string().nullable().default(null),
  id: z.string(),
  name: z.string(),
  slug: z.string(),
});

/** Every workspace the caller may join without an invite. */
export const JoinableWorkspaceListReadSchema = z.looseObject({
  workspaces: z.array(JoinableWorkspaceReadSchema),
});

/** One label as the API returns it, with the same `scope`, `hidden` and `inherited_name` a status carries. */
export const LabelReadSchema = z.looseObject({
  allow_multiple: z.boolean().default(false),
  color: z.string(),
  description: z.string().nullable().default(null),
  hidden: z.boolean().default(false),
  id: z.string(),
  inherited_name: z.string().nullable().default(null),
  is_group: z.boolean().default(false),
  name: z.string(),
  parent_id: z.string().nullable().default(null),
  scope: z.enum(['team', 'parent', 'workspace']).default('team'),
});

/** The body the labels list route answers with. */
export const LabelListReadSchema = z.looseObject({
  labels: z.array(LabelReadSchema),
});

/** What a label merge did, so far or in full. */
export const LabelMergeReadSchema = z.looseObject({
  complete: z.boolean().default(true),
  issues_updated: z.number().default(0),
  source_label_id: z.string(),
  source_name: z.string(),
  target: LabelReadSchema,
  templates_updated: z.number().default(0),
  views_updated: z.number().default(0),
});

/** What the optional phases of importing one Linear team would create, whether switched on or not. */
export const LinearPreviewTeamReadSchema = z.looseObject({
  linear_key: z.string(),
  linear_team_id: z.string(),
  name: z.string(),
  new_statuses: z.array(z.string()),
  new_templates: z.array(z.string()),
  status_count: z.number(),
  team_id: z.string(),
  template_count: z.number(),
});

/** What a Linear import would create in each team, computed without writing anything. */
export const LinearImportPreviewReadSchema = z.looseObject({
  teams: z.array(LinearPreviewTeamReadSchema),
});

/** One team the key can read in Linear. */
export const LinearTeamReadSchema = z.looseObject({
  id: z.string(),
  key: z.string(),
  name: z.string(),
});

/** Every team the key can read in Linear. */
export const LinearTeamListReadSchema = z.looseObject({
  items: z.array(LinearTeamReadSchema),
});

/** The far side's status on a link, so a row can draw its glyph. */
export const LinkStatusReadSchema = z.looseObject({
  category: z.enum([
    'backlog',
    'unstarted',
    'started',
    'completed',
    'cancelled',
  ]),
  color: z.string().nullable().default(null),
  icon: z.string().nullable().default(null),
  id: z.string(),
  name: z.string(),
});

/** One link as the API returns it, joined with the far side for display. */
export const LinkReadSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  issue_id: z.string(),
  link_id: z.string(),
  target_issue_id: z.string(),
  target_key: z.string(),
  target_status: LinkStatusReadSchema.nullable().default(null),
  target_title: z.string(),
  type: z.enum([
    'blocks',
    'blocked_by',
    'relates_to',
    'duplicate_of',
    'duplicated_by',
  ]),
});

/** The body the links list route answers with, both directions together. */
export const LinkListReadSchema = z.looseObject({
  links: z.array(LinkReadSchema),
});

/** The caller's folds on one list that is not a saved view, empty when nothing is folded. */
export const ListFoldsReadSchema = z.looseObject({
  collapsed_groups: z.array(z.string()).default(() => []),
  list_key: z.string(),
});

/** What the page posts to GitHub: the manifest, and the url carrying the signed state. */
export const ManifestStartSchema = z.looseObject({
  expires_at: z.string(),
  manifest: z.record(z.string(), z.unknown()),
  post_url: z.string(),
});

/** Media tokens for the file attachments on one issue, keyed by attachment id. */
export const MediaTokensReadSchema = z.looseObject({
  downloads_blocked_until: z.string().nullable().default(null),
  expires_at: z.string(),
  tokens: z.record(z.string(), z.string()),
});

/** The comment one feed entry is, cut to an excerpt. */
export const MemberCommentReadSchema = z.looseObject({
  body: z.string(),
  comment_id: z.string(),
  parent_comment_id: z.string().nullable().default(null),
});

/** One entry of a member's feed: a change they made or a comment they wrote. */
export const MemberActivityReadSchema = z.looseObject({
  activity: ActivityReadSchema.nullable().default(null),
  comment: MemberCommentReadSchema.nullable().default(null),
  created_at: z.string(),
  id: z.string(),
  issue_id: z.string(),
  issue_key: z.string(),
  issue_title: z.string(),
  team_id: z.string(),
  type: z.enum(['issue_change', 'comment']),
});

/** The `MemberActivityListRead` response shape. */
export const MemberActivityListReadSchema = z.looseObject({
  activity: z.array(MemberActivityReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** A member's current status, as every read surface answers it. */
export const UserStatusReadSchema = z.looseObject({
  away: z.boolean(),
  emoji: z.string(),
  set_at: z.string(),
  text: z.string(),
  until: z.string().nullable().default(null),
});

/** One workspace member, joined with the user row for a renderable identity. */
export const MemberReadSchema = z.looseObject({
  aliases: z.array(z.string()).default(() => []),
  avatar_url: z.string().nullable().default(null),
  display_name: z.string(),
  email: z.string(),
  full_name: z.string().default(''),
  invite_id: z.string().nullable().default(null),
  joined_at: z.string(),
  last_active_at: z.string().nullable().default(null),
  previous_handles: z.array(z.string()).default(() => []),
  role: z.enum(['owner', 'admin', 'member', 'guest', 'viewer', 'app']),
  status: z.enum(['active', 'suspended', 'invited']).default('active'),
  suspended_at: z.string().nullable().default(null),
  suspended_by: z.string().nullable().default(null),
  user_id: z.string(),
  user_status: UserStatusReadSchema.nullable().default(null),
});

/** What a bulk action did to one member. */
export const MemberBulkResultSchema = z.looseObject({
  error_code: z.string().nullable().default(null),
  member: MemberReadSchema.nullable().default(null),
  message: z.string().nullable().default(null),
  outcome: z.enum(['changed', 'unchanged', 'skipped']),
  user_id: z.string(),
});

/** What a bulk member action answers with: one result per named member, in request order, and the tallies. */
export const MemberBulkReadSchema = z.looseObject({
  changed: z.number().default(0),
  results: z.array(MemberBulkResultSchema),
  skipped: z.number().default(0),
  unchanged: z.number().default(0),
});

/** The body the members list route answers with. */
export const MemberListReadSchema = z.looseObject({
  members: z.array(MemberReadSchema),
});

/** One workspace member as their page shows them. */
export const MemberProfileReadSchema = z.looseObject({
  avatar_url: z.string().nullable().default(null),
  display_name: z.string(),
  full_name: z.string().default(''),
  joined_at: z.string(),
  role: z.enum(['owner', 'admin', 'member', 'guest', 'viewer', 'app']),
  team_ids: z.array(z.string()).default(() => []),
  timezone: z.string().nullable().default(null),
  user_id: z.string(),
  user_status: UserStatusReadSchema.nullable().default(null),
});

/** What converting a milestone into a project answers with. */
export const MilestoneConversionReadSchema = z.looseObject({
  moved_issue_ids: z.array(z.string()).default(() => []),
  project: ProjectReadSchema,
});

/** One project milestone as the API returns it, with its progress counts and points. */
export const MilestoneReadSchema = z.looseObject({
  counts: CountsReadSchema,
  created_at: z.string(),
  created_by: z.string(),
  description: z.string().nullable().default(null),
  measure: z.enum(['points', 'issues']).default('issues'),
  milestone_id: z.string(),
  name: z.string(),
  points: CountsReadSchema.default(() => CountsReadSchema.parse({})),
  progress: CountsReadSchema.default(() => CountsReadSchema.parse({})),
  project_id: z.string(),
  sort_order: z.string(),
  status_counts: z.record(z.string(), z.number()).default(() => ({})),
  target_date: z.string().nullable().default(null),
  updated_at: z.string(),
  workspace_id: z.string(),
});

/** The `MilestoneListRead` response shape. */
export const MilestoneListReadSchema = z.looseObject({
  milestones: z.array(MilestoneReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** Who is on call for a schedule at one instant; `user_id` is `None` when nobody covers it. */
export const OnCallReadSchema = z.looseObject({
  at: z.string(),
  layer_id: z.string().nullable().default(null),
  override_id: z.string().nullable().default(null),
  schedule_id: z.string(),
  source: z.enum(['override', 'layer']).nullable().default(null),
  user_id: z.string().nullable().default(null),
});

/** One override as the API returns it. */
export const OverrideReadSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  ends_at: z.string(),
  id: z.string(),
  schedule_id: z.string(),
  starts_at: z.string(),
  user_id: z.string(),
});

/** Every override of a schedule, earliest start first. */
export const OverrideListReadSchema = z.looseObject({
  overrides: z.array(OverrideReadSchema),
});

/** A team's parent and sub-issue auto-close settings as the API returns them. */
export const ParentAutoCloseSettingsReadSchema = z.looseObject({
  close_parent: z.boolean(),
  close_sub_issues: z.boolean(),
  team_id: z.string(),
  updated_at: z.string().nullable().default(null),
});

/** One target as the API returns it. */
export const TargetReadSchema = z.looseObject({
  id: z.string(),
  kind: z.enum(['schedule', 'user']),
});

/** One step as the API returns it. */
export const StepReadSchema = z.looseObject({
  delay_minutes: z.number(),
  targets: z.array(TargetReadSchema),
});

/** One policy as the API returns it. */
export const PolicyReadSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  description: z.string(),
  id: z.string(),
  name: z.string(),
  repeat: z.number(),
  steps: z.array(StepReadSchema),
  team_id: z.string(),
  updated_at: z.string(),
});

/** Every policy of a team, oldest first. */
export const PolicyListReadSchema = z.looseObject({
  escalation_policies: z.array(PolicyReadSchema),
});

/** Where a run of a policy begun at `started_at` stands at `at`, and whom it notifies there. */
export const PositionReadSchema = z.looseObject({
  acknowledged_at: z.string().nullable().default(null),
  at: z.string(),
  cycle: z.number(),
  exhausted: z.boolean(),
  next_escalation_at: z.string().nullable().default(null),
  policy_id: z.string(),
  responders: z.array(z.string()),
  started_at: z.string(),
  step_index: z.number(),
  step_started_at: z.string(),
});

/** One recorded change to a project as the API returns it. */
export const ProjectActivityReadSchema = z.looseObject({
  activity_id: z.string(),
  actor_id: z.string(),
  created_at: z.string(),
  field: z.string().nullable().default(null),
  from: z.unknown().default(null),
  kind: z.enum([
    'created',
    'field_changed',
    'milestone_added',
    'milestone_removed',
    'milestone_changed',
    'milestone_converted',
    'converted_from_milestone',
    'link_added',
    'link_removed',
    'link_changed',
    'archived',
    'unarchived',
  ]),
  link_id: z.string().nullable().default(null),
  milestone_id: z.string().nullable().default(null),
  project_id: z.string(),
  source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  to: z.unknown().default(null),
});

/** The `ProjectActivityListRead` response shape. */
export const ProjectActivityListReadSchema = z.looseObject({
  activity: z.array(ProjectActivityReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** Where the recent completion rate takes a project's remaining scope. */
export const ProjectProjectionReadSchema = z.looseObject({
  days_past_target: z.number().nullable().default(null),
  expected_date: z.string().nullable().default(null),
  rate_per_day: z.number(),
});

/** A project's daily scope, started and completed figures, from the day its series opens to today. */
export const ProjectHistoryReadSchema = z.looseObject({
  days: z.array(CycleHistoryPointSchema),
  measure: z.enum(['points', 'issues']),
  project_id: z.string(),
  projection: ProjectProjectionReadSchema.nullable().default(null),
  recorded_since: z.string().nullable().default(null),
  start_date: z.string().nullable().default(null),
  target_date: z.string().nullable().default(null),
  target_date_resolution: z
    .enum(['day', 'month', 'quarter', 'half', 'year'])
    .nullable()
    .default(null),
  today: z.string(),
});

/** One project label as the API returns it, with how many projects carry it. */
export const ProjectLabelReadSchema = z.looseObject({
  color: z.string(),
  created_at: z.string(),
  description: z.string().nullable().default(null),
  id: z.string(),
  name: z.string(),
  project_count: z.number().default(0),
  team_id: z.string().nullable().default(null),
  updated_at: z.string(),
});

/** The body the project labels list route answers with, by name. */
export const ProjectLabelListReadSchema = z.looseObject({
  labels: z.array(ProjectLabelReadSchema),
});

/** The `ProjectLinkListRead` response shape. */
export const ProjectLinkListReadSchema = z.looseObject({
  links: z.array(ProjectLinkReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** The `ProjectListRead` response shape. */
export const ProjectListReadSchema = z.looseObject({
  next_cursor: z.string().nullable().default(null),
  projects: z.array(ProjectReadSchema),
});

/** One dependency read from the path project's side. */
export const ProjectRelationReadSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  project_id: z.string(),
  relation_id: z.string(),
  target_project_id: z.string(),
  type: z.enum(['blocks', 'blocked_by']),
});

/** The `ProjectRelationListRead` response shape. */
export const ProjectRelationListReadSchema = z.looseObject({
  next_cursor: z.string().nullable().default(null),
  relations: z.array(ProjectRelationReadSchema),
});

/** One project status as the API returns it, with how many projects sit in it. */
export const ProjectStatusReadSchema = z.looseObject({
  category: z.enum([
    'backlog',
    'planned',
    'in_progress',
    'paused',
    'completed',
    'canceled',
  ]),
  color: z.string().nullable().default(null),
  created_at: z.string(),
  description: z.string().nullable().default(null),
  id: z.string(),
  is_default: z.boolean(),
  name: z.string(),
  position: z.number(),
  project_count: z.number().default(0),
  team_id: z.string().nullable().default(null),
  updated_at: z.string(),
});

/** The body the project statuses list route answers with, by category then position. */
export const ProjectStatusListReadSchema = z.looseObject({
  statuses: z.array(ProjectStatusReadSchema),
});

/** One reply on a project or initiative update as the API returns it. */
export const ProjectUpdateCommentReadSchema = z.looseObject({
  author: AuthorReadSchema,
  author_id: z.string(),
  body: z.string(),
  can_edit: z.boolean().default(false),
  comment_id: z.string(),
  created_at: z.string(),
  edited_at: z.string().nullable().default(null),
  initiative_id: z.string().nullable().default(null),
  mentions: z.array(z.string()).default(() => []),
  project_id: z.string().nullable().default(null),
  reactions: z.array(ReactionGroupReadSchema).default(() => []),
  source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  update_id: z.string(),
  workspace_id: z.string(),
});

/** An update's whole thread, oldest reply first. */
export const ProjectUpdateCommentListReadSchema = z.looseObject({
  comments: z.array(ProjectUpdateCommentReadSchema),
});

/** One milestone's progress as a project update recorded it, in the project's measure. */
export const MilestoneSnapshotReadSchema = z.looseObject({
  completed: z.number().default(0),
  milestone_id: z.string(),
  name: z.string(),
  total: z.number().default(0),
});

/** Where a project stood when an update was posted, as the API returns it. */
export const ProjectUpdateSnapshotReadSchema = z.looseObject({
  completed: z.number().default(0),
  lead_id: z.string().nullable().default(null),
  lead_name: z.string().nullable().default(null),
  measure: z.enum(['points', 'issues']).default('issues'),
  milestones: z.array(MilestoneSnapshotReadSchema).default(() => []),
  percent: z.number().default(0),
  status: z
    .enum([
      'backlog',
      'planned',
      'in_progress',
      'paused',
      'completed',
      'canceled',
    ])
    .nullable()
    .default(null),
  status_id: z.string().nullable().default(null),
  status_name: z.string().nullable().default(null),
  target_date: z.string().nullable().default(null),
  target_date_resolution: z
    .enum(['day', 'month', 'quarter', 'half', 'year'])
    .nullable()
    .default(null),
  total: z.number().default(0),
});

/** One project update as the API returns it. */
export const ProjectUpdateReadSchema = z.looseObject({
  author_id: z.string(),
  body: z.string(),
  can_edit: z.boolean().default(false),
  comment_count: z.number().default(0),
  created_at: z.string(),
  edited_at: z.string().nullable().default(null),
  health: z.enum(['on_track', 'at_risk', 'off_track']),
  hide_details: z.boolean().default(false),
  previous_snapshot: ProjectUpdateSnapshotReadSchema.nullable().default(null),
  project_id: z.string(),
  reactions: z.array(ReactionGroupReadSchema).default(() => []),
  recent_updates: z.array(RecentUpdateReadSchema).default(() => []),
  snapshot: ProjectUpdateSnapshotReadSchema.nullable().default(null),
  source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  update_id: z.string(),
  updated_at: z.string(),
  workspace_id: z.string(),
});

/** The `ProjectUpdateListRead` response shape. */
export const ProjectUpdateListReadSchema = z.looseObject({
  next_cursor: z.string().nullable().default(null),
  updates: z.array(ProjectUpdateReadSchema),
});

/** One linked pull request matching a search, with the keys of the visible issues it links. */
export const PullRequestHitReadSchema = z.looseObject({
  author_login: z.string(),
  issue_keys: z.array(z.string()).default(() => []),
  number: z.number(),
  repository_full_name: z.string(),
  state: z.enum(['open', 'draft', 'merged', 'closed']),
  title: z.string(),
  updated_at: z.string(),
  url: z.string(),
});

/** The linked pull requests matching a search, exact references first and then newest first, capped. */
export const PullRequestSearchReadSchema = z.looseObject({
  pull_requests: z.array(PullRequestHitReadSchema).default(() => []),
});

/** How many of the caller's "for me" Pulse entries are unread, capped at 99. */
export const PulseCountReadSchema = z.looseObject({
  unread: z.number(),
  unread_is_lower_bound: z.boolean().default(false),
});

/** Whether the caller follows a project or initiative in Pulse. */
export const PulseFollowReadSchema = z.looseObject({
  explicit: z.boolean(),
  following: z.boolean(),
});

/** One Pulse entry as the API returns it. */
export const PulseItemReadSchema = z.looseObject({
  actor_id: z.string().nullable().default(null),
  actor_name: z.string().default(''),
  body: z.string().nullable().default(null),
  created_at: z.string(),
  edited_at: z.string().nullable().default(null),
  event_id: z.string(),
  event_type: z.enum([
    'project_update',
    'initiative_update',
    'project_health',
    'initiative_health',
    'milestone_completed',
  ]),
  health: z.enum(['on_track', 'at_risk', 'off_track']).nullable().default(null),
  initiative_id: z.string().nullable().default(null),
  initiative_name: z.string().nullable().default(null),
  milestone_id: z.string().nullable().default(null),
  milestone_name: z.string().nullable().default(null),
  previous_health: z
    .enum(['on_track', 'at_risk', 'off_track'])
    .nullable()
    .default(null),
  project_color: z.string().nullable().default(null),
  project_icon: z
    .enum([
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
    ])
    .nullable()
    .default(null),
  project_id: z.string().nullable().default(null),
  project_name: z.string().nullable().default(null),
  source: z
    .enum(['web', 'mcp', 'cli', 'api', 'github', 'system', 'email', 'slack'])
    .nullable()
    .default(null),
  subject_type: z.enum(['project', 'initiative']),
  unread: z.boolean().default(false),
  update_id: z.string().nullable().default(null),
  workspace_id: z.string(),
});

/** The `PulseListRead` response shape. */
export const PulseListReadSchema = z.looseObject({
  items: z.array(PulseItemReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** When the caller's Pulse was marked read up to. */
export const PulseReadMarkerSchema = z.looseObject({ read_at: z.string() });

/** The body the reactions list route answers with. */
export const ReactionListReadSchema = z.looseObject({
  reactions: z.array(ReactionGroupReadSchema),
});

/** One recurring issue as the API returns it. */
export const RecurringReadSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  day_of_month: z.number().nullable().default(null),
  frequency: z.enum(['daily', 'weekly', 'monthly']),
  id: z.string(),
  interval: z.number(),
  last_issue_id: z.string().nullable().default(null),
  last_issue_key: z.string().nullable().default(null),
  last_run_at: z.string().nullable().default(null),
  next_run_at: z.string().nullable().default(null),
  paused: z.boolean(),
  paused_reason: z
    .enum(['template_deleted', 'creator_cannot_write', 'create_failed'])
    .nullable()
    .default(null),
  starts_on: z.string(),
  team_id: z.string(),
  template_id: z.string(),
  template_name: z.string().nullable().default(null),
  time: z.string(),
  timezone: z.string(),
  upcoming_runs: z.array(z.string()).default(() => []),
  updated_at: z.string(),
  weekdays: z.array(z.number()).default(() => []),
});

/** The body a recurring issue list answers with, and the team's default timezone. */
export const RecurringListReadSchema = z.looseObject({
  default_timezone: z.string(),
  recurring_issues: z.array(RecurringReadSchema),
});

/** What one backfill call did, and the cursor to continue from, null when it is done. */
export const ReleaseBackfillReadSchema = z.looseObject({
  deployments_not_found: z.array(z.number()).default(() => []),
  deployments_scanned: z.number(),
  deployments_skipped: z.number().default(0),
  environment: z.string(),
  github_calls: z.number().default(0),
  message: z.string().nullable().default(null),
  next_cursor: z.string().nullable().default(null),
  pull_reads_skipped: z.number().default(0),
  rate_limit: z.number().nullable().default(null),
  rate_limit_remaining: z.number().nullable().default(null),
  release_ids: z.array(z.string()),
  releases_created: z.number(),
  releases_updated: z.number(),
  resume_after: z.string().nullable().default(null),
  source: z.string().default('github_deployment'),
  stalled: z.boolean().default(false),
  stopped_early: z.boolean().default(false),
  team_id: z.string(),
  unreadable_deployment_ids: z.array(z.number()).default(() => []),
  unreadable_tags: z.array(z.string()).default(() => []),
});

/** One release a promotion carried, or the promotion that carried one, as a detail page links it. */
export const IncludedReleaseReadSchema = z.looseObject({
  created_at: z.string(),
  current_stage: ReleaseStageReadSchema.nullable().default(null),
  issue_count: z.number(),
  name: z.string(),
  pr_number: z.number().nullable().default(null),
  pr_url: z.string().nullable().default(null),
  release_id: z.string(),
  sha: z.string().nullable().default(null),
});

/** One issue a release carried, as its notes list it. */
export const ReleaseIssueReadSchema = z.looseObject({
  issue_id: z.string(),
  key: z.string(),
  status_category: z
    .enum(['backlog', 'unstarted', 'started', 'completed', 'cancelled'])
    .nullable()
    .default(null),
  status_id: z.string(),
  title: z.string(),
});

/** One release with its issues and the notes built from them. */
export const ReleaseDetailReadSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string().nullable().default(null),
  current_stage: ReleaseStageReadSchema.nullable().default(null),
  description: z.string().nullable().default(null),
  github_release_url: z.string().nullable().default(null),
  included_count: z.number().default(0),
  included_in: z.string().nullable().default(null),
  included_in_release: IncludedReleaseReadSchema.nullable().default(null),
  included_releases: z.array(IncludedReleaseReadSchema).default(() => []),
  issue_count: z.number(),
  issues: z.array(ReleaseIssueReadSchema),
  name: z.string(),
  notes: z.string(),
  pr_number: z.number().nullable().default(null),
  pr_url: z.string().nullable().default(null),
  previous_sha: z.string().nullable().default(null),
  release_id: z.string(),
  repository: z.string().nullable().default(null),
  repository_id: z.string().nullable().default(null),
  sha: z.string().nullable().default(null),
  skipped_issues: z.array(z.string()).default(() => []),
  source: z.enum([
    'manual',
    'api',
    'github_deployment',
    'github_tag',
    'github_release',
  ]),
  stages: z.array(ReleaseStageReadSchema),
  status_counts: z.record(z.string(), z.number()).default(() => ({})),
  team_id: z.string(),
  updated_at: z.string(),
  url: z.string().nullable().default(null),
  version: z.string().nullable().default(null),
  workspace_id: z.string(),
});

/** One release with the issues it carries, as an issue list groups and labels its rows by it. */
export const ReleaseIndexEntryReadSchema = z.looseObject({
  created_at: z.string(),
  current_stage: ReleaseStageReadSchema.nullable().default(null),
  included_in: z.string().nullable().default(null),
  issue_ids: z.array(z.string()).default(() => []),
  name: z.string(),
  release_id: z.string(),
  stage_position: z.number().default(-1),
  team_id: z.string(),
});

/** Every release of the teams the caller can see, newest first, each with its issues. */
export const ReleaseIndexReadSchema = z.looseObject({
  releases: z.array(ReleaseIndexEntryReadSchema),
});

/** One release as a listing shows it. */
export const ReleaseReadSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string().nullable().default(null),
  current_stage: ReleaseStageReadSchema.nullable().default(null),
  description: z.string().nullable().default(null),
  github_release_url: z.string().nullable().default(null),
  included_count: z.number().default(0),
  included_in: z.string().nullable().default(null),
  issue_count: z.number(),
  name: z.string(),
  pr_number: z.number().nullable().default(null),
  pr_url: z.string().nullable().default(null),
  previous_sha: z.string().nullable().default(null),
  release_id: z.string(),
  repository: z.string().nullable().default(null),
  repository_id: z.string().nullable().default(null),
  sha: z.string().nullable().default(null),
  source: z.enum([
    'manual',
    'api',
    'github_deployment',
    'github_tag',
    'github_release',
  ]),
  stages: z.array(ReleaseStageReadSchema),
  status_counts: z.record(z.string(), z.number()).default(() => ({})),
  team_id: z.string(),
  updated_at: z.string(),
  url: z.string().nullable().default(null),
  version: z.string().nullable().default(null),
  workspace_id: z.string(),
});

/** The `ReleaseListRead` response shape. */
export const ReleaseListReadSchema = z.looseObject({
  next_cursor: z.string().nullable().default(null),
  releases: z.array(ReleaseReadSchema),
});

/** One stage of a team's release pipeline. */
export const PipelineStageReadSchema = z.looseObject({
  github_environments: z.array(z.string()),
  name: z.string(),
  publish_github_release: z.boolean().default(false),
  stage_id: z.string(),
  status_id: z.string().nullable().default(null),
});

/** A team's ordered release stages. `configured` is false while the team runs on the default. */
export const ReleasePipelineReadSchema = z.looseObject({
  configured: z.boolean(),
  stages: z.array(PipelineStageReadSchema),
  team_id: z.string(),
});

/** One pending reminder of the caller's on any kind of subject, with the subject as it reads now. */
export const ReminderReadSchema = z.looseObject({
  created_at: z.string(),
  entity_id: z.string(),
  entity_type: z.enum(['issue', 'project', 'initiative', 'document']),
  issue_key: z.string().nullable().default(null),
  remind_at: z.string(),
  team_id: z.string().default(''),
  title: z.string(),
});

/** The caller's pending reminders on every kind of subject, soonest first. */
export const ReminderListReadSchema = z.looseObject({
  reminders: z.array(ReminderReadSchema).default(() => []),
});

/** What records a repository's releases, and the status its tags move closed issues to. */
export const RepositoryReleaseSourceReadSchema = z.looseObject({
  kind: z
    .enum(['deployments', 'tags', 'github_releases'])
    .default('deployments'),
  move_issues: z.boolean().default(true),
  status_id: z.string().nullable().default(null),
  tag_pattern: z.string().nullable().default(null),
});

/** One repository the installation can see, the team it feeds and what records that team's releases. */
export const RepositoryReadSchema = z.looseObject({
  default_branch: z.string(),
  full_name: z.string(),
  linked_at: z.string(),
  name: z.string(),
  private: z.boolean(),
  release_source: RepositoryReleaseSourceReadSchema.default(() =>
    RepositoryReleaseSourceReadSchema.parse({})
  ),
  repository_id: z.string(),
  team_id: z.string().nullable().default(null),
});

/** How many pull requests sit in each group. */
export const ReviewCountsReadSchema = z.looseObject({
  approved: z.number().default(0),
  changes_requested: z.number().default(0),
  needs_review: z.number().default(0),
});

/** One issue a listed pull request links, among those the caller can see. */
export const ReviewIssueReadSchema = z.looseObject({
  issue_id: z.string(),
  key: z.string(),
  team_id: z.string(),
  title: z.string(),
});

/** One pull request on the caller's Reviews list. */
export const ReviewItemReadSchema = z.looseObject({
  author_login: z.string(),
  ci_state: z.enum(['none', 'pending', 'success', 'failure']),
  created_at: z.string().nullable().default(null),
  group: z.enum(['needs_review', 'changes_requested', 'approved']),
  issues: z.array(ReviewIssueReadSchema).default(() => []),
  number: z.number(),
  repository_full_name: z.string(),
  repository_id: z.string(),
  review_state: z.enum(['none', 'pending', 'approved', 'changes_requested']),
  state: z.enum(['open', 'draft']),
  title: z.string(),
  updated_at: z.string().nullable().default(null),
  url: z.string(),
});

/** The caller's Reviews list, grouped in the order the page draws it. */
export const ReviewsReadSchema = z.looseObject({
  counts: ReviewCountsReadSchema,
  github_linked: z.boolean(),
  items: z.array(ReviewItemReadSchema),
});

/** One cycle or project as the roadmap draws it. */
export const RoadmapEntryReadSchema = z.looseObject({
  color: z.string().nullable().default(null),
  counts: CountsReadSchema,
  health: z.enum(['on_track', 'at_risk', 'off_track']).nullable().default(null),
  icon: z
    .enum([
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
    ])
    .nullable()
    .default(null),
  id: z.string(),
  kind: z.enum(['cycle', 'project']),
  measure: z.enum(['points', 'issues']).default('issues'),
  name: z.string(),
  priority: z
    .enum(['none', 'urgent', 'high', 'medium', 'low'])
    .nullable()
    .default(null),
  progress: CountsReadSchema.default(() => CountsReadSchema.parse({})),
  start_date: z.string().nullable().default(null),
  start_date_resolution: z
    .enum(['day', 'month', 'quarter', 'half', 'year'])
    .nullable()
    .default(null),
  status: z.string(),
  status_id: z.string().nullable().default(null),
  target_date: z.string().nullable().default(null),
  target_date_resolution: z
    .enum(['day', 'month', 'quarter', 'half', 'year'])
    .nullable()
    .default(null),
  team_id: z.string(),
  team_ids: z.array(z.string()),
});

/** The `RoadmapListRead` response shape. */
export const RoadmapListReadSchema = z.looseObject({
  entries: z.array(RoadmapEntryReadSchema),
  next_cursor: z.string().nullable().default(null),
});

/** One participant as the API returns it. */
export const ParticipantReadSchema = z.looseObject({
  id: z.string(),
  kind: z.literal('user'),
});

/** A layer's restriction as the API returns it. */
export const RestrictionReadSchema = z.looseObject({
  end: z.string(),
  start: z.string(),
  weekdays: z.array(z.number()),
});

/** One layer as the API returns it. */
export const LayerReadSchema = z.looseObject({
  handoff_time: z.string(),
  layer_id: z.string(),
  name: z.string(),
  participants: z.array(ParticipantReadSchema),
  restriction: RestrictionReadSchema.nullable().default(null),
  rotation_days: z.number(),
  starts_on: z.string(),
});

/** One schedule as the API returns it; layers rise in priority in list order. */
export const ScheduleReadSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  description: z.string(),
  id: z.string(),
  layers: z.array(LayerReadSchema),
  name: z.string(),
  team_id: z.string(),
  timezone: z.string(),
  updated_at: z.string(),
});

/** Every schedule of a team, oldest first. */
export const ScheduleListReadSchema = z.looseObject({
  schedules: z.array(ScheduleReadSchema),
});

/** One live SCIM bearer token, without its secret. */
export const ScimTokenReadSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  key_id: z.string(),
  last_used_at: z.string().nullable().default(null),
  name: z.string(),
  prefix: z.string(),
});

/** What an identity provider needs to provision the workspace: the base URL and the live tokens. */
export const ScimSettingsReadSchema = z.looseObject({
  base_url: z.string(),
  tokens: z.array(ScimTokenReadSchema),
});

/** The one response that carries a SCIM token's plaintext. */
export const ScimTokenCreatedSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  key_id: z.string(),
  last_used_at: z.string().nullable().default(null),
  name: z.string(),
  prefix: z.string(),
  secret: z.string(),
});

/** One comment whose body holds every term, with its issue or document and an excerpt around the first match. */
export const SearchCommentReadSchema = z.looseObject({
  author_id: z.string(),
  comment_id: z.string(),
  created_at: z.string(),
  document_id: z.string().nullable().default(null),
  document_title: z.string().nullable().default(null),
  issue_id: z.string(),
  issue_key: z.string(),
  issue_title: z.string(),
  snippet: z.string(),
  team_id: z.string(),
});

/** One initiative whose name or description holds every term. */
export const SearchInitiativeReadSchema = z.looseObject({
  health: z.enum(['on_track', 'at_risk', 'off_track']).nullable().default(null),
  initiative_id: z.string(),
  name: z.string(),
  owner_id: z.string().nullable().default(null),
  status: z.enum(['planned', 'active', 'completed']),
  target_date: z.string().nullable().default(null),
  target_date_resolution: z
    .enum(['day', 'month', 'quarter', 'half', 'year'])
    .nullable()
    .default(null),
  updated_at: z.string(),
});

/** One project whose name or description holds every term, with the teams the caller sees on it. */
export const SearchProjectReadSchema = z.looseObject({
  color: z.string().nullable().default(null),
  health: z.enum(['on_track', 'at_risk', 'off_track']).nullable().default(null),
  icon: z.string().nullable().default(null),
  lead_id: z.string().nullable().default(null),
  name: z.string(),
  project_id: z.string(),
  status: z.enum([
    'backlog',
    'planned',
    'in_progress',
    'paused',
    'completed',
    'canceled',
  ]),
  status_id: z.string().default(''),
  target_date: z.string().nullable().default(null),
  target_date_resolution: z
    .enum(['day', 'month', 'quarter', 'half', 'year'])
    .nullable()
    .default(null),
  team_ids: z.array(z.string()).default(() => []),
  updated_at: z.string(),
});

/** One search hit: enough of an issue to render a row with its status, plus its score. */
export const SearchResultReadSchema = z.looseObject({
  assignee_id: z.string().nullable().default(null),
  issue_id: z.string(),
  key: z.string(),
  priority: z.string().nullable().default(null),
  score: z.number(),
  status_category: z
    .enum(['backlog', 'unstarted', 'started', 'completed', 'cancelled'])
    .nullable()
    .default(null),
  status_color: z.string().nullable().default(null),
  status_icon: z.string().nullable().default(null),
  status_id: z.string(),
  status_name: z.string().nullable().default(null),
  team_id: z.string(),
  title: z.string(),
  updated_at: z.string(),
});

/** Every search hit, grouped by kind and ranked within each. No cursor, per the contract. */
export const SearchReadSchema = z.looseObject({
  comments: z.array(SearchCommentReadSchema).default(() => []),
  documents: z.array(DocumentSummaryReadSchema).default(() => []),
  initiatives: z.array(SearchInitiativeReadSchema).default(() => []),
  projects: z.array(SearchProjectReadSchema).default(() => []),
  results: z.array(SearchResultReadSchema).default(() => []),
});

/** The one response that carries the plaintext token. */
export const ShareLinkCreatedSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  expires_at: z.string().nullable().default(null),
  revoked_at: z.string().nullable().default(null),
  target_id: z.string(),
  target_type: z.enum(['issue', 'view', 'filter']),
  team_id: z.string(),
  title: z.string(),
  token: z.string(),
  token_hash: z.string(),
  url: z.string(),
});

/** One share link as the settings list renders it. Carries no live token. */
export const ShareLinkReadSchema = z.looseObject({
  created_at: z.string(),
  created_by: z.string(),
  expires_at: z.string().nullable().default(null),
  revoked_at: z.string().nullable().default(null),
  target_id: z.string(),
  target_type: z.enum(['issue', 'view', 'filter']),
  team_id: z.string(),
  title: z.string(),
  token_hash: z.string(),
  url: z.string(),
});

/** The list envelope, one plural key, per the contract's list shape. */
export const ShareLinkListReadSchema = z.looseObject({
  share_links: z.array(ShareLinkReadSchema),
});

/** One comment on a shared issue. */
export const SharedCommentSchema = z.looseObject({
  author_name: z.string(),
  body: z.string(),
  created_at: z.string(),
});

/** A label as a public reader sees it: its display, never its id. */
export const SharedLabelSchema = z.looseObject({
  color: z.string(),
  name: z.string(),
});

/** A status as a public reader sees it: its display, never its id. */
export const SharedStatusSchema = z.looseObject({
  category: z.string(),
  color: z.string().nullable().default(null),
  icon: z.string().nullable().default(null),
  name: z.string(),
});

/** One shared issue, in full, bounded by the one row the token resolved. */
export const SharedIssueSchema = z.looseObject({
  assignee_name: z.string().nullable().default(null),
  body: z.string(),
  comments: z.array(SharedCommentSchema).default(() => []),
  created_at: z.string(),
  downloads_blocked_until: z.string().nullable().default(null),
  due_date: z.string().nullable().default(null),
  estimate: z.number().nullable().default(null),
  issue_key: z.string(),
  labels: z.array(SharedLabelSchema).default(() => []),
  media: z.record(z.string(), z.string()).default(() => ({})),
  priority: z.enum(['none', 'urgent', 'high', 'medium', 'low']),
  start_date: z.string().nullable().default(null),
  status: SharedStatusSchema.nullable().default(null),
  title: z.string(),
  updated_at: z.string(),
});

/** What the first anonymous read answers: enough to render a heading. */
export const SharedTargetSchema = z.looseObject({
  shared_at: z.string(),
  target_type: z.enum(['issue', 'view']),
  team_name: z.string(),
  title: z.string(),
  workspace_name: z.string(),
});

/** One team member, joined with their user row for display. */
export const TeamMemberReadSchema = z.looseObject({
  added_at: z.string(),
  avatar_url: z.string().nullable().default(null),
  display_name: z.string(),
  email: z.string(),
  full_name: z.string().default(''),
  role: z.enum(['admin', 'member']),
  user_id: z.string(),
  user_status: UserStatusReadSchema.nullable().default(null),
});

/** One team's statuses, labels, members and cycles, its statuses and labels as differences from the workspace's. */
export const SharedTeamConfigReadSchema = z.looseObject({
  cycles: z.array(CycleReadSchema),
  hidden_label_ids: z.array(z.string()),
  hidden_status_ids: z.array(z.string()),
  labels: z.array(LabelReadSchema),
  members: z.array(TeamMemberReadSchema),
  statuses: z.array(StatusReadSchema),
  team_id: z.string(),
});

/** The body answered with `share_workspace_rows`: the workspace statuses and labels once, then each team. */
export const SharedTeamConfigListReadSchema = z.looseObject({
  teams: z.array(SharedTeamConfigReadSchema),
  workspace_labels: z.array(LabelReadSchema),
  workspace_statuses: z.array(StatusReadSchema),
});

/** One row of a shared view's listing. The summary fields and nothing else. */
export const SharedIssueSummarySchema = z.looseObject({
  assignee_name: z.string().nullable().default(null),
  issue_key: z.string(),
  priority: z.enum(['none', 'urgent', 'high', 'medium', 'low']),
  status: SharedStatusSchema.nullable().default(null),
  title: z.string(),
  updated_at: z.string(),
});

/** A page of a shared view's issues, with the cursor for the next one. */
export const SharedViewPageSchema = z.looseObject({
  issues: z.array(SharedIssueSummarySchema),
  next_cursor: z.string().nullable().default(null),
});

/** What importing one Shortcut team would bring over. */
export const ShortcutPreviewTeamReadSchema = z.looseObject({
  epics: z.number(),
  iterations: z.number(),
  matched_owners: z.number(),
  name: z.string(),
  new_labels: z.array(z.string()),
  shortcut_team_id: z.string(),
  statuses: z.array(StatusMappingReadSchema),
  stories: z.number(),
  stories_capped: z.boolean(),
  team_id: z.string(),
  unmatched_owners: z.number(),
});

/** What a Shortcut import would do, team by team, computed without writing anything. */
export const ShortcutImportPreviewReadSchema = z.looseObject({
  teams: z.array(ShortcutPreviewTeamReadSchema),
});

/** One team the token can read in Shortcut. */
export const ShortcutTeamReadSchema = z.looseObject({
  id: z.string(),
  key: z.string(),
  name: z.string(),
});

/** Every team the token can read in Shortcut that is not archived. */
export const ShortcutTeamListReadSchema = z.looseObject({
  items: z.array(ShortcutTeamReadSchema),
});

/** One possible duplicate of a draft title: enough to render a row and open it. */
export const SimilarIssueReadSchema = z.looseObject({
  issue_id: z.string(),
  key: z.string(),
  score: z.number(),
  status_category: z
    .enum(['backlog', 'unstarted', 'started', 'completed', 'cancelled'])
    .nullable()
    .default(null),
  status_color: z.string().nullable().default(null),
  status_icon: z.string().nullable().default(null),
  status_id: z.string(),
  status_name: z.string().nullable().default(null),
  team_id: z.string(),
  title: z.string(),
});

/** The possible duplicates of a draft title, best match first, capped rather than paged. */
export const SimilarListReadSchema = z.looseObject({
  results: z.array(SimilarIssueReadSchema).default(() => []),
});

/** A team's SLA rules as the API returns them. */
export const SlaSettingsReadSchema = z.looseObject({
  calendar: z.enum(['calendar', 'business_days']).default('calendar'),
  enabled: z.boolean(),
  high_hours: z.number().nullable().default(null),
  low_hours: z.number().nullable().default(null),
  medium_hours: z.number().nullable().default(null),
  paused_status_ids: z.array(z.string()).default(() => []),
  start_mode: z
    .enum(['on_triage_exit', 'on_creation'])
    .default('on_triage_exit'),
  team_id: z.string(),
  updated_at: z.string().nullable().default(null),
  urgent_hours: z.number().nullable().default(null),
});

/** One Slack channel the bot can post to. */
export const SlackChannelReadSchema = z.looseObject({
  id: z.string(),
  is_private: z.boolean().default(false),
  name: z.string(),
});

/** Whether this environment has a Slack App and whether this workspace installed it. */
export const SlackConnectionReadSchema = z.looseObject({
  configured: z.boolean(),
  installed: z.boolean(),
  installed_at: z.string().nullable().default(null),
  installed_by: z.string().nullable().default(null),
  slack_team_id: z.string().nullable().default(null),
  slack_team_name: z.string().nullable().default(null),
});

/** Where to send a workspace admin to add the Slack App, and when that link stops working. */
export const SlackInstallUrlReadSchema = z.looseObject({
  expires_at: z.string(),
  url: z.string(),
});

/** A team's emoji reaction intake: whether Slack is ready for it and what files a message. */
export const SlackIntakeReadSchema = z.looseObject({
  channel_ids: z.array(z.string()).default(() => []),
  configured: z.boolean(),
  emoji: z.string().nullable().default(null),
  enabled: z.boolean().default(false),
  installed: z.boolean(),
  message_channel_ids: z.array(z.string()).default(() => []),
  reinstall: z.boolean().default(false),
  updated_at: z.string().nullable().default(null),
});

/** Whether the caller's personal notifications reach their Slack direct messages. */
export const SlackLinkReadSchema = z.looseObject({
  available: z.boolean(),
  configured: z.boolean(),
  linked: z.boolean().default(false),
  linked_at: z.string().nullable().default(null),
  problem: z.string().nullable().default(null),
  slack_team_name: z.string().nullable().default(null),
  slack_user_id: z.string().nullable().default(null),
});

/** Whether a team posts status changes into the Slack threads its issues came from. */
export const SlackStatusPostsReadSchema = z.looseObject({
  configured: z.boolean(),
  enabled: z.boolean().default(true),
  installed: z.boolean(),
  private_asks: z.boolean().default(false),
  updated_at: z.string().nullable().default(null),
});

/** Whether a workspace could move to a slug, and why not when it cannot. */
export const SlugAvailabilityReadSchema = z.looseObject({
  available: z.boolean(),
  reason: z
    .enum(['invalid', 'reserved', 'taken', 'current'])
    .nullable()
    .default(null),
  slug: z.string(),
});

/** One domain and the TXT record that proves it. */
export const SsoDomainReadSchema = z.looseObject({
  added_at: z.string(),
  domain: z.string(),
  lapsed: z.boolean().default(false),
  lapsed_at: z.string().nullable().default(null),
  record_name: z.string(),
  record_type: z.string(),
  record_value: z.string(),
  verified: z.boolean(),
  verified_at: z.string().nullable().default(null),
});

/** The workspace a single sign-on session belongs to, after joining it if needed. */
export const SsoJoinReadSchema = z.looseObject({
  created: z.boolean(),
  name: z.string(),
  slug: z.string(),
  workspace_id: z.string(),
});

/** What the workspace registers with its identity provider. */
export const ServiceProviderReadSchema = z.looseObject({
  oidc_redirect_uri: z.string(),
  saml_acs_url: z.string(),
  saml_entity_id: z.string(),
  saml_metadata_url: z.string(),
});

/** The stored connection, without its secret. */
export const SsoConnectionReadSchema = z.looseObject({
  display_name: z.string(),
  has_client_secret: z.boolean(),
  oidc_client_id: z.string(),
  oidc_issuer: z.string(),
  oidc_scopes: z.array(z.string()),
  protocol: z.enum(['oidc', 'saml']),
  saml_certificate_count: z.number(),
  saml_idp_entity_id: z.string(),
  saml_idp_sso_url: z.string(),
  tested: z.boolean(),
  tested_at: z.string().nullable().default(null),
  updated_at: z.string(),
});

/** Everything the single sign-on settings section shows. */
export const SsoSettingsReadSchema = z.looseObject({
  available: z.boolean(),
  can_require: z.boolean(),
  connection: SsoConnectionReadSchema.nullable().default(null),
  current_session_sso: z.boolean(),
  domains: z.array(SsoDomainReadSchema),
  require_sso: z.boolean(),
  service_provider: ServiceProviderReadSchema,
});

/** One issue line of a digest section. */
export const StandupItemSchema = z.looseObject({
  at: z.string().nullable().default(null),
  count: z.number().default(0),
  due_date: z.string().nullable().default(null),
  issue_id: z.string(),
  key: z.string(),
  project_id: z.string().nullable().default(null),
  project_name: z.string().nullable().default(null),
  status_id: z.string(),
  title: z.string(),
});

/** One project update a person posted in the window. */
export const StandupProjectUpdateSchema = z.looseObject({
  body: z.string(),
  created_at: z.string(),
  health: z.enum(['on_track', 'at_risk', 'off_track']),
  project_id: z.string(),
  project_name: z.string(),
  update_id: z.string(),
});

/** Everything one person did and carries in one digest. */
export const StandupPersonSchema = z.looseObject({
  blocked: z.array(StandupItemSchema).default(() => []),
  commented: z.array(StandupItemSchema).default(() => []),
  completed: z.array(StandupItemSchema).default(() => []),
  display_name: z.string(),
  due_soon: z.array(StandupItemSchema).default(() => []),
  note: z.string().nullable().default(null),
  overdue: z.array(StandupItemSchema).default(() => []),
  project_updates: z.array(StandupProjectUpdateSchema).default(() => []),
  started: z.array(StandupItemSchema).default(() => []),
  user_id: z.string(),
});

/** One team's digest for one date, grouped by person. */
export const StandupDigestSchema = z.looseObject({
  cadence: z.enum(['daily', 'weekly']),
  date: z.string(),
  generated_at: z.string(),
  people: z.array(StandupPersonSchema).default(() => []),
  send_time: z.string(),
  team_id: z.string(),
  team_key: z.string(),
  team_name: z.string(),
  timezone: z.string(),
  window_end: z.string(),
  window_start: z.string(),
});

/** The caller's note for one digest date, `body` null when there is none. */
export const StandupNoteReadSchema = z.looseObject({
  body: z.string().nullable().default(null),
  date: z.string(),
  team_id: z.string(),
  updated_at: z.string().nullable().default(null),
  user_id: z.string(),
});

/** A team's standup digest settings, with the date the next digest is cut. */
export const StandupSettingsReadSchema = z.looseObject({
  cadence: z.enum(['off', 'daily', 'weekly']),
  next_digest_date: z.string(),
  send_time: z.string(),
  team_id: z.string(),
  timezone: z.string(),
  updated_at: z.string().nullable().default(null),
  weekday: z.number(),
});

/** The body the statuses list route answers with, ordered by position. */
export const StatusListReadSchema = z.looseObject({
  statuses: z.array(StatusReadSchema),
});

/** The attachment bytes a workspace downloaded in this UTC calendar month. */
export const DownloadUsageReadSchema = z.looseObject({
  limit_bytes: z.number(),
  resets_at: z.string(),
  used_bytes: z.number(),
});

/** The workspace's pooled attachment storage and downloads, against what its plan allows. */
export const StorageUsageReadSchema = z.looseObject({
  downloads: DownloadUsageReadSchema.nullable().default(null),
  limit_bytes: z.number(),
  plan: z.string(),
  used_bytes: z.number(),
});

/** The acknowledgement returned to Stripe for a webhook delivery. */
export const StripeWebhookAckSchema = z.looseObject({
  duplicate: z.boolean().default(false),
  handled: z.boolean(),
  received: z.boolean().default(true),
});

/** One person following the issue, named so the rail needs no second read. */
export const SubscriberReadSchema = z.looseObject({
  avatar_url: z.string().nullable().default(null),
  created_at: z.string(),
  display_name: z.string(),
  reason: z.enum(['creator', 'assignee', 'commenter', 'mentioned', 'manual']),
  user_id: z.string(),
});

/** Everyone following the issue, and whether the caller is one of them. */
export const SubscribersReadSchema = z.looseObject({
  subscribed: z.boolean(),
  subscribers: z.array(SubscriberReadSchema),
});

/** One team as the API returns it, carrying the caller's team role. */
export const TeamReadSchema = z.looseObject({
  created_at: z.string(),
  description: z.string().nullable().default(null),
  estimate_allow_zero: z.boolean().default(false),
  estimate_count_unestimated: z.boolean().default(false),
  estimate_extended: z.boolean().default(false),
  estimate_scale: z.enum([
    'off',
    'exponential',
    'fibonacci',
    'linear',
    'tshirt',
  ]),
  icon_url: z.string().nullable().default(null),
  id: z.string(),
  is_member: z.boolean().default(false),
  key_prefix: z.string(),
  member_count: z.number().default(0),
  name: z.string(),
  parent_team_id: z.string().nullable().default(null),
  private: z.boolean().default(false),
  required_fields: z
    .array(
      z.enum(['project', 'labels', 'estimate', 'priority', 'assignee', 'cycle'])
    )
    .default(() => []),
  retired_at: z.string().nullable().default(null),
  retired_by: z.string().nullable().default(null),
  retired_key_prefixes: z.array(z.string()).default(() => []),
  role: z.enum(['admin', 'member']).nullable().default(null),
  sync_pr_labels: z.boolean().default(true),
  timezone: z.string().default('UTC'),
  updated_at: z.string(),
  workspace_id: z.string(),
});

/** The reference data a local store needs beside the issues, filtered to what the caller may read. */
export const SyncReferenceReadSchema = z.looseObject({
  cycles: z.array(CycleReadSchema),
  etag: z.string().default(''),
  members: z.array(MemberReadSchema),
  milestones: z.array(MilestoneReadSchema),
  projects: z.array(ProjectReadSchema),
  team_labels: z.record(z.string(), z.array(LabelReadSchema)),
  team_statuses: z.record(z.string(), z.array(StatusReadSchema)),
  teams: z.array(TeamReadSchema),
  workspace_labels: z.array(LabelReadSchema),
});

/** One issue as a local store keeps it: every list field, no description, and its revision. */
export const SyncIssueReadSchema = z.looseObject({
  archived_at: z.string().nullable().default(null),
  assignee_id: z.string().nullable().default(null),
  blocked_by_open_count: z.number().default(0),
  blocking_count: z.number().default(0),
  body_version: z.string().default(''),
  cancelled_at: z.string().nullable().default(null),
  completed_at: z.string().nullable().default(null),
  created_at: z.string(),
  created_by: z.string(),
  cycle_added_at: z.string().nullable().default(null),
  cycle_id: z.string().nullable().default(null),
  delegate_id: z.string().nullable().default(null),
  deleted_at: z.string().nullable().default(null),
  deleted_by: z.string().nullable().default(null),
  due_date: z.string().nullable().default(null),
  estimate: z.string().nullable().default(null),
  external_ref: z.string().nullable().default(null),
  id: z.string(),
  in_triage: z.boolean().default(false),
  key: z.string(),
  label_ids: z.array(z.string()).default(() => []),
  number: z.number(),
  parent_id: z.string().nullable().default(null),
  parent_key: z.string().nullable().default(null),
  parent_title: z.string().nullable().default(null),
  priority: z.enum(['none', 'urgent', 'high', 'medium', 'low']),
  private: z.boolean().default(false),
  progress: ProgressReadSchema,
  project_id: z.string().nullable().default(null),
  project_milestone_id: z.string().nullable().default(null),
  pull_request_summary: PullRequestSummaryReadSchema.nullable().default(null),
  relation_count: z.number().default(0),
  release_held_at: z.string().nullable().default(null),
  release_held_by: z.string().nullable().default(null),
  requester: IssueRequesterReadSchema.nullable().default(null),
  revision: z.number().default(0),
  sla_breaches_at: z.string().nullable().default(null),
  sla_calendar: z.enum(['calendar', 'business_days']).default('calendar'),
  sla_paused_at: z.string().nullable().default(null),
  sla_started_at: z.string().nullable().default(null),
  sla_status: z
    .enum(['none', 'on_track', 'at_risk', 'breached'])
    .default('none'),
  sla_timezone: z.string().nullable().default(null),
  snoozed_until: z.string().nullable().default(null),
  sort_order: z.string().nullable().default(null),
  start_date: z.string().nullable().default(null),
  started_at: z.string().nullable().default(null),
  status_changed_at: z.string().nullable().default(null),
  status_id: z.string(),
  team_id: z.string(),
  title: z.string(),
  updated_at: z.string(),
  workspace_id: z.string(),
});

/** What changed in one team since its cursor. */
export const SyncTeamChangesReadSchema = z.looseObject({
  cursor: z.string(),
  issues: z.array(SyncIssueReadSchema).default(() => []),
  removed_ids: z.array(z.string()).default(() => []),
  resync_required: z.boolean().default(false),
  team_id: z.string(),
});

/** One pull of the workspace change feed. */
export const SyncChangesReadSchema = z.looseObject({
  reference: SyncReferenceReadSchema.nullable().default(null),
  teams: z.array(SyncTeamChangesReadSchema),
  teams_added: z.array(z.string()).default(() => []),
  teams_removed: z.array(z.string()).default(() => []),
});

/** One page of a team's issues for a bootstrap. */
export const SyncIssuePageReadSchema = z.looseObject({
  issues: z.array(SyncIssueReadSchema),
  next_cursor: z.string().nullable().default(null),
  team_cursor: z.string().nullable().default(null),
});

/** One team's statuses, labels, members and cycles, each as its own list route answers it. */
export const TeamConfigReadSchema = z.looseObject({
  cycles: z.array(CycleReadSchema),
  labels: z.array(LabelReadSchema),
  members: z.array(TeamMemberReadSchema),
  statuses: z.array(StatusReadSchema),
  team_id: z.string(),
});

/** The full body, one entry per team the caller finds, each with its full statuses and labels. */
export const TeamConfigListReadSchema = z.looseObject({
  teams: z.array(TeamConfigReadSchema),
});

/** The display options one team page opens with, each null where the page keeps its built-in default. */
export const DisplayOptionsBodySchema = z.looseObject({
  completed_window: z
    .enum(['all', 'past_week', 'past_month', 'none'])
    .nullable()
    .default(null),
  group_by: z
    .union([
      z.enum([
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
      z.templateLiteral(['label_group:', z.string()]),
      z.literal('none'),
    ])
    .nullable()
    .default(null),
  group_header: z.enum(['count', 'estimate']).nullable().default(null),
  layout: z.enum(['list', 'board']).nullable().default(null),
  order_completed_by_recency: z.boolean().nullable().default(null),
  ordering: z
    .enum([
      'updated_desc',
      'created_desc',
      'key_asc',
      'priority_desc',
      'due_asc',
      'sla_asc',
      'manual',
      'status_asc',
      'start_asc',
      'estimate_desc',
      'customer_requests_desc',
      'customer_important_desc',
      'customer_revenue_desc',
      'completed_desc',
      'links_desc',
    ])
    .nullable()
    .default(null),
  ordering_reversed: z.boolean().nullable().default(null),
  show_archived: z.boolean().nullable().default(null),
  show_empty_groups: z.boolean().nullable().default(null),
  show_sub_issues: z.boolean().nullable().default(null),
  sub_group_by: z
    .union([
      z.enum([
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
      z.templateLiteral(['label_group:', z.string()]),
      z.literal('none'),
    ])
    .nullable()
    .default(null),
  visible_properties: z
    .array(
      z.enum([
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
      ])
    )
    .nullable()
    .default(null),
});

/** The view insights panel a list opens with for every viewer without picks of their own. */
export const InsightsDisplaySchema = z.looseObject({
  group_by: z
    .enum([
      'status',
      'status_category',
      'assignee',
      'creator',
      'priority',
      'label',
      'project',
      'cycle',
      'estimate',
      'team',
    ])
    .nullable()
    .default(null),
  layout: z.enum(['both', 'chart', 'table']).nullable().default(null),
  measure: z
    .enum([
      'count',
      'points',
      'cycle_time',
      'lead_time',
      'triage_time',
      'issue_age',
    ])
    .nullable()
    .default(null),
  segment_by: z
    .enum([
      'status',
      'status_category',
      'assignee',
      'creator',
      'priority',
      'label',
      'project',
      'cycle',
      'estimate',
      'team',
    ])
    .nullable()
    .default(null),
});

/** How the person arranges the workspace projects list. */
export const ProjectsDisplaySchema = z.looseObject({
  closed: z.enum(['all', 'fortnight', 'month', 'none']).default('fortnight'),
  columns: z
    .string()
    .default(
      'summary,dependencies,health,priority,status,lead,start,target,teams,progress'
    ),
  dependencies: z.enum(['show', 'hide']).default('show'),
  direction: z.enum(['asc', 'desc']).default('asc'),
  empty: z.enum(['show', 'hide']).default('show'),
  group: z
    .enum([
      'status',
      'health',
      'priority',
      'initiative',
      'lead',
      'member',
      'label',
      'team',
      'start_date',
      'target_date',
      'none',
    ])
    .default('status'),
  layout: z.enum(['list', 'board', 'timeline']).default('list'),
  lead_team: z.enum(['all', 'lead']).default('all'),
  order: z
    .enum([
      'target',
      'start',
      'name',
      'priority',
      'progress',
      'created',
      'updated',
      'customers',
      'important',
      'manual',
    ])
    .default('target'),
  rows: z
    .enum([
      'status',
      'health',
      'priority',
      'initiative',
      'lead',
      'member',
      'label',
      'team',
      'start_date',
      'target_date',
      'none',
    ])
    .default('none'),
  zoom: z.enum(['week', 'month', 'quarter', 'year']).default('month'),
});

/** A team's display defaults as the API returns them, null for a page on its built-in default. */
export const TeamDisplayDefaultsReadSchema = z.looseObject({
  board_display: DisplayOptionsBodySchema.nullable().default(null),
  effective_projects_display: ProjectsDisplaySchema.default(() =>
    ProjectsDisplaySchema.parse({})
  ),
  insights_display: InsightsDisplaySchema.nullable().default(null),
  list_display: DisplayOptionsBodySchema.nullable().default(null),
  projects_display: ProjectsDisplaySchema.nullable().default(null),
  team_id: z.string(),
  updated_at: z.string().nullable().default(null),
  updated_by: z.string().nullable().default(null),
});

/** The body the teams list route answers with. */
export const TeamListReadSchema = z.looseObject({
  teams: z.array(TeamReadSchema),
});

/** The body the team members list route answers with. */
export const TeamMemberListReadSchema = z.looseObject({
  members: z.array(TeamMemberReadSchema),
});

/** Which of one team's issue events reach the caller's inbox, every one off by default. */
export const TeamNotificationSubscriptionReadSchema = z.looseObject({
  cancelled: z.boolean().default(false),
  completed: z.boolean().default(false),
  issue_created: z.boolean().default(false),
  team_id: z.string(),
  triage: z.boolean().default(false),
});

/** How one team's issues sync with one GitHub repository. */
export const TeamSyncReadSchema = z.looseObject({
  allow_public_two_way: z.boolean().default(false),
  created_at: z.string(),
  created_by: z.string(),
  direction: z.enum(['two_way', 'github_to_standupless']),
  enabled: z.boolean(),
  full_name: z.string(),
  public_demoted_at: z.string().nullable().default(null),
  repository_id: z.string(),
  repository_private: z.boolean().default(true),
  sync_labels: z.boolean(),
  team_id: z.string(),
  updated_at: z.string(),
});

/** The body a template list answers with, and the template a new issue starts from. */
export const TemplateListReadSchema = z.looseObject({
  default_template_id: z.string().nullable().default(null),
  non_member_default_template_id: z.string().nullable().default(null),
  templates: z.array(TemplateReadSchema),
});

/** A team's template settings as the API returns them. */
export const TemplateSettingsReadSchema = z.looseObject({
  default_document_template_id: z.string().nullable().default(null),
  default_project_template_id: z.string().nullable().default(null),
  default_template_id: z.string().nullable().default(null),
  default_update_template_id: z.string().nullable().default(null),
  effective_default_document_template_id: z.string().nullable().default(null),
  effective_default_project_template_id: z.string().nullable().default(null),
  effective_default_template_id: z.string().nullable().default(null),
  effective_default_update_template_id: z.string().nullable().default(null),
  effective_non_member_default_template_id: z.string().nullable().default(null),
  non_member_default_template_id: z.string().nullable().default(null),
  team_id: z.string(),
});

/** One stretch of a timeline: who covers it, from when until when, and what put them there. */
export const TimelineSpanReadSchema = z.looseObject({
  ends_at: z.string(),
  layer_id: z.string().nullable().default(null),
  override_id: z.string().nullable().default(null),
  source: z.enum(['override', 'layer']),
  starts_at: z.string(),
  user_id: z.string(),
});

/** What one layer alone puts on call over the window, before overrides and higher layers. */
export const LayerTimelineReadSchema = z.looseObject({
  layer_id: z.string(),
  name: z.string(),
  spans: z.array(TimelineSpanReadSchema),
});

/** A schedule resolved over a window. */
export const TimelineReadSchema = z.looseObject({
  ends_at: z.string(),
  layers: z.array(LayerTimelineReadSchema),
  overrides: z.array(TimelineSpanReadSchema),
  schedule_id: z.string(),
  spans: z.array(TimelineSpanReadSchema),
  starts_at: z.string(),
  timezone: z.string(),
});

/** One rule moving an issue when a pull request event happens. */
export const TransitionReadSchema = z.looseObject({
  branch_pattern: z.string().nullable().default(null),
  is_default: z.boolean().default(false),
  status_id: z.string().nullable(),
  team_id: z.string(),
  transition_id: z.string(),
  trigger: z.string(),
});

/** What a matching rule does; `team_id` moves the issue to that team. */
export const TriageRuleActionsReadSchema = z.looseObject({
  add_label_ids: z.array(z.string()).default(() => []),
  assignee_id: z.string().nullable().default(null),
  priority: z
    .enum(['urgent', 'high', 'medium', 'low'])
    .nullable()
    .default(null),
  project_id: z.string().nullable().default(null),
  team_id: z.string().nullable().default(null),
});

/** What an issue entering triage must match; every field given must hold, an empty filter matches all. */
export const TriageRuleFilterBodySchema = z.looseObject({
  creator_ids: z.array(z.string()).default(() => []),
  label_ids: z.array(z.string()).default(() => []),
  priorities: z
    .array(z.enum(['none', 'urgent', 'high', 'medium', 'low']))
    .default(() => []),
  sources: z
    .array(z.enum(['web', 'form', 'mcp', 'cli', 'api', 'github', 'system']))
    .default(() => []),
  text: z.string().nullable().default(null),
});

/** One triage rule as the API returns it; `warning` says why a broken rule is off. */
export const TriageRuleReadSchema = z.looseObject({
  actions: TriageRuleActionsReadSchema,
  continue_after: z.boolean(),
  enabled: z.boolean(),
  filter: TriageRuleFilterBodySchema,
  name: z.string(),
  rule_id: z.string(),
  warning: z.string().nullable().default(null),
});

/** A team's triage settings as the API returns them. */
export const TriageSettingsReadSchema = z.looseObject({
  enabled: z.boolean(),
  require_priority: z.boolean().default(false),
  responsibility_action: z.enum(['notify', 'assign']).default('notify'),
  responsible_user_ids: z.array(z.string()).default(() => []),
  rules: z.array(TriageRuleReadSchema).default(() => []),
  team_id: z.string(),
  updated_at: z.string().nullable().default(null),
});

/** How many issues wait in one team's triage inbox, snoozed ones excluded. */
export const TriageTeamCountSchema = z.looseObject({
  count: z.number(),
  team_id: z.string(),
});

/** Every visible team with triage on and its waiting count. */
export const TriageSummaryReadSchema = z.looseObject({
  teams: z.array(TriageTeamCountSchema).default(() => []),
});

/** One of the caller's status update drafts, with the project or initiative it sits on. */
export const UpdateDraftReadSchema = z.looseObject({
  body: z.string(),
  created_at: z.string(),
  health: z.enum(['on_track', 'at_risk', 'off_track']).nullable().default(null),
  initiative_id: z.string().nullable().default(null),
  project_id: z.string().nullable().default(null),
  target_kind: z.enum(['project', 'initiative']),
  target_name: z.string().nullable().default(null),
  updated_at: z.string(),
});

/** The caller's status update drafts, newest saved first. */
export const UpdateDraftListReadSchema = z.looseObject({
  drafts: z.array(UpdateDraftReadSchema),
});

/** The presigned PUT and the exact headers the client has to send. */
export const UploadTicketReadSchema = z.looseObject({
  expires_at: z.string(),
  headers: z.record(z.string(), z.string()),
  max_bytes: z.number(),
  s3_key: z.string(),
  ticket: z.string(),
  upload_id: z.string(),
  url: z.string(),
});

/** How the person arranges the workspace initiatives list. */
export const InitiativesDisplaySchema = z.looseObject({
  columns: z
    .string()
    .default('health,team,owner,projects,start,target,progress'),
  completed: z.enum(['show', 'hide']).default('show'),
  grouping: z
    .enum(['status', 'team', 'owner', 'health', 'target_date'])
    .default('status'),
  layout: z.enum(['list', 'timeline']).default('list'),
  order: z
    .enum(['manual', 'target', 'name', 'progress', 'created', 'updated'])
    .default('target'),
  zoom: z.enum(['week', 'month', 'quarter', 'year']).default('month'),
});

/** Where one kind of notification is delivered: the inbox, email, chat direct messages and push. */
export const NotificationChannelsSchema = z.looseObject({
  chat: z.boolean().default(true),
  email: z.boolean(),
  in_app: z.boolean(),
  push: z.boolean().default(true),
});

/** The weekly hours a person takes notifications in, read in their own timezone. */
export const WorkingHoursSchema = z.looseObject({
  days: z.array(z.enum(['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'])),
  end: z.string().default('17:00'),
  start: z.string().default('09:00'),
});

/** The caller's own account, in the shape the frontend's `UserRead` expects. */
export const UserReadSchema = z.looseObject({
  activity_filter: z.enum(['all', 'comments']).default('all'),
  auto_assign_to_self: z.boolean().default(false),
  auto_grant_new_scopes: z.boolean().default(false),
  avatar_url: z.string().nullable().default(null),
  branch_copy_assigns: z.boolean().default(true),
  branch_copy_starts: z.boolean().default(true),
  code_theme: z
    .enum(['app', 'light', 'dark', 'light_high_contrast', 'dark_high_contrast'])
    .default('app'),
  convert_emoticons: z.boolean().default(true),
  display_name: z.string(),
  email: z.string(),
  email_format: z.enum(['digest', 'immediate']).default('digest'),
  email_notifications: z.boolean(),
  email_verified: z.boolean(),
  font_size: z.enum(['small', 'default', 'large']).default('default'),
  full_name: z.string().default(''),
  home_view: z
    .enum(['home', 'inbox', 'my_issues', 'projects', 'pulse', 'views'])
    .default('home'),
  id: z.string(),
  initiatives_display: InitiativesDisplaySchema.default(() =>
    InitiativesDisplaySchema.parse({})
  ),
  initiatives_display_saved: z.boolean().default(false),
  kind: z.enum(['user', 'app']).default('user'),
  name_display: z.enum(['username', 'full_name']).default('username'),
  notification_preferences: z.record(z.string(), NotificationChannelsSchema),
  notifications_paused_until: z.string().nullable().default(null),
  pointer_cursors: z.boolean().default(false),
  priority_inbox: z.boolean().default(true),
  priority_kinds: z
    .array(
      z.enum([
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
        'app_approval_requested',
        'app_approval_decided',
        'download_limit_near',
      ])
    )
    .default(() => []),
  projects_display: ProjectsDisplaySchema.default(() =>
    ProjectsDisplaySchema.parse({})
  ),
  projects_display_saved: z.boolean().default(false),
  pulse_digest: z.enum(['off', 'daily', 'weekly']).default('off'),
  sidebar_badge_style: z.enum(['count', 'dot']).default('count'),
  sidebar_items: z
    .record(z.string(), z.enum(['show', 'more', 'hide']))
    .default(() => ({})),
  theme: z.enum(['system', 'light', 'dark']).nullable().default(null),
  timezone: z.string().nullable().default(null),
  two_factor: z.boolean().default(false),
  underline_links: z.boolean().default(false),
  urgent_bypasses_pause: z.boolean().default(false),
  week_start: z.enum(['monday', 'sunday', 'saturday']).default('monday'),
  working_hours: WorkingHoursSchema.nullable().default(null),
});

/** The active or next cycle's current scope, which capacity guidance weighs. */
export const CycleCapacityReadSchema = z.looseObject({
  carried_in: z.number(),
  carried_in_points: z.number(),
  cycle_id: z.string(),
  end_date: z.string(),
  name: z.string(),
  scope_issues: z.number(),
  scope_points: z.number(),
  start_date: z.string(),
  status: z.enum(['upcoming', 'active', 'completed', 'cancelled']),
});

/** One completed cycle's delivered work, frozen at its end date. */
export const VelocityCycleReadSchema = z.looseObject({
  carried_out: z.number(),
  carried_out_points: z.number(),
  completed_issues: z.number(),
  completed_points: z.number(),
  cycle_id: z.string(),
  end_date: z.string(),
  name: z.string(),
  scope_issues: z.number(),
  scope_points: z.number(),
  start_date: z.string(),
});

/** A team's velocity over its last completed cycles, oldest first. */
export const VelocityReadSchema = z.looseObject({
  average_issues: z.number(),
  average_points: z.number(),
  cycles: z.array(VelocityCycleReadSchema),
  estimate_scale: z.string(),
  team_id: z.string(),
  upcoming: CycleCapacityReadSchema.nullable().default(null),
});

/** One saved view as the API returns it. */
export const ViewReadSchema = z.looseObject({
  collapsed_groups: z.array(z.string()).default(() => []),
  color: z
    .enum([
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
    ])
    .nullable()
    .default(null),
  completed_window: z
    .enum(['all', 'past_week', 'past_month', 'none'])
    .default('all'),
  created_at: z.string(),
  description: z.string().nullable().default(null),
  entity: z.enum(['issues', 'projects']).default('issues'),
  favorite: z.boolean().default(false),
  filter: z.record(z.string(), z.unknown()).default(() => ({})),
  group_by: z
    .union([
      z.enum([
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
      z.templateLiteral(['label_group:', z.string()]),
    ])
    .nullable()
    .default(null),
  group_header: z.enum(['count', 'estimate']).default('count'),
  icon: z.string().nullable().default(null),
  insights_display: InsightsDisplaySchema.nullable().default(null),
  kind: z.enum(['list', 'board']),
  layout: z.enum(['list', 'board']),
  name: z.string(),
  order_completed_by_recency: z.boolean().default(false),
  ordering: z
    .enum([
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
    ])
    .nullable()
    .default(null),
  ordering_reversed: z.boolean().default(false),
  owner_id: z.string(),
  projects_display: ProjectsDisplaySchema.nullable().default(null),
  scope: z.enum(['personal', 'team', 'workspace']),
  show_archived: z.boolean().default(false),
  show_completed: z.boolean().default(true),
  show_sub_issues: z.boolean().default(true),
  sort: z.enum([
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
  ]),
  sub_group_by: z
    .union([
      z.enum([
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
      z.templateLiteral(['label_group:', z.string()]),
    ])
    .nullable()
    .default(null),
  subscribed: z.boolean().default(false),
  subscriber_count: z.number().default(0),
  team_id: z.string().nullable().default(null),
  updated_at: z.string(),
  view_id: z.string(),
  visible_properties: z
    .array(
      z.enum([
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
      ])
    )
    .nullable()
    .default(null),
  workspace_id: z.string(),
});

/** Every saved view a listing answers with. */
export const ViewListReadSchema = z.looseObject({
  views: z.array(ViewReadSchema).default(() => []),
});

/** One try at posting a delivery: what came back and how long it took. */
export const DeliveryAttemptReadSchema = z.looseObject({
  at: z.string(),
  attempt: z.number(),
  error: z.string().nullable().default(null),
  latency_ms: z.number(),
  response_body: z.string().default(''),
  status_code: z.number(),
});

/** One entry in a webhook's delivery log. */
export const WebhookDeliveryReadSchema = z.looseObject({
  action: z.enum(['create', 'update', 'remove', 'ping']),
  attempts: z.array(DeliveryAttemptReadSchema),
  created_at: z.string(),
  delivery_id: z.string(),
  event_type: z.string(),
  is_test: z.boolean(),
  next_attempt_at: z.string().nullable().default(null),
  redelivery_of: z.string().nullable().default(null),
  request_body: z.string(),
  request_truncated: z.boolean(),
  state: z.enum(['pending', 'retrying', 'delivered', 'failed']),
  updated_at: z.string(),
  webhook_id: z.string(),
});

/** One outbound webhook. */
export const WebhookEndpointReadSchema = z.looseObject({
  consecutive_failures: z.number().default(0),
  created_at: z.string(),
  created_by: z.string(),
  disabled_at: z.string().nullable().default(null),
  disabled_reason: z.string().nullable().default(null),
  enabled: z.boolean(),
  label: z.string(),
  last_delivery_at: z.string().nullable().default(null),
  last_status: z.number().nullable().default(null),
  resource_types: z.array(
    z.enum([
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
    ])
  ),
  secret: z.string().nullable().default(null),
  secret_hint: z.string(),
  team_id: z.string().nullable().default(null),
  updated_at: z.string(),
  url: z.string(),
  webhook_id: z.string(),
});

/** The person who authorized a client, as a workspace admin sees them. */
export const ConnectedAppMemberReadSchema = z.looseObject({
  display_name: z.string(),
  email: z.string(),
  id: z.string(),
});

/** One member's grant to one client in this workspace. */
export const WorkspaceConnectedAppReadSchema = z.looseObject({
  authorized_at: z.string().nullable().default(null),
  client_id: z.string(),
  client_name: z.string(),
  last_used_at: z.string().nullable().default(null),
  scopes: z.array(z.string()),
  user: ConnectedAppMemberReadSchema,
});

/** Every member grant in the workspace, most recently used first. */
export const WorkspaceConnectedAppListReadSchema = z.looseObject({
  apps: z.array(WorkspaceConnectedAppReadSchema),
});

/** The workspace display defaults as the API returns them. */
export const WorkspaceDisplayDefaultsReadSchema = z.looseObject({
  effective_projects_display: ProjectsDisplaySchema.default(() =>
    ProjectsDisplaySchema.parse({})
  ),
  projects_display: ProjectsDisplaySchema.nullable().default(null),
  updated_at: z.string().nullable().default(null),
  updated_by: z.string().nullable().default(null),
});

/** One export job, with a short-lived download link once it is ready. */
export const WorkspaceExportReadSchema = z.looseObject({
  counts: z.record(z.string(), z.number()).default(() => ({})),
  created_at: z.string(),
  download_expires_at: z.string().nullable().default(null),
  download_url: z.string().nullable().default(null),
  emails_masked: z.boolean(),
  error: z.string().nullable().default(null),
  expires_at: z.string().nullable().default(null),
  export_id: z.string(),
  finished_at: z.string().nullable().default(null),
  format_version: z.number(),
  requested_by: z.string(),
  size_bytes: z.number().default(0),
  started_at: z.string().nullable().default(null),
  status: z.enum(['queued', 'running', 'ready', 'failed']),
  workspace_id: z.string(),
});

/** A workspace's most recent exports, newest first. */
export const WorkspaceExportListReadSchema = z.looseObject({
  items: z.array(WorkspaceExportReadSchema),
});

/** Which areas of the product are on for the workspace, every one on unless an admin turned it off. */
export const WorkspaceFeaturesSchema = z.looseObject({
  customers: z.boolean().default(true),
  documents: z.boolean().default(true),
  initiatives: z.boolean().default(true),
  pulse: z.boolean().default(true),
  releases: z.boolean().default(true),
});

/** One workspace as the API returns it. */
export const WorkspaceReadSchema = z.looseObject({
  accent_color: z.string().nullable().default(null),
  auth_policy_allowed_methods: z
    .array(z.enum(['password', 'google', 'github', 'apple', 'passkey']))
    .nullable()
    .default(null),
  auth_policy_blocked: z.boolean().default(false),
  auth_policy_reason: z
    .enum(['two_factor', 'sign_in_method', 'sso'])
    .nullable()
    .default(null),
  branch_format: z
    .enum(['key_title', 'user_key_title', 'key'])
    .default('key_title'),
  created_at: z.string(),
  deletion_scheduled_at: z.string().nullable().default(null),
  deletion_scheduled_by: z.string().nullable().default(null),
  features: WorkspaceFeaturesSchema.default(() =>
    WorkspaceFeaturesSchema.parse({})
  ),
  icon_url: z.string().nullable().default(null),
  id: z.string(),
  invite_permission: z.enum(['admins', 'members']).default('admins'),
  name: z.string(),
  plan: z.string(),
  project_update_interval_days: z
    .union([z.literal(0), z.literal(7), z.literal(14), z.literal(30)])
    .default(7),
  purge_after: z.string().nullable().default(null),
  retired_slugs: z.array(z.string()).default(() => []),
  role: z
    .enum(['owner', 'admin', 'member', 'guest', 'viewer', 'app'])
    .nullable()
    .default(null),
  slug: z.string(),
  team_creation_permission: z.enum(['admins', 'members']).default('members'),
  third_party_app_approvals: z.boolean().default(false),
});

/** The body `GET /api/workspaces` answers with. */
export const WorkspaceListReadSchema = z.looseObject({
  workspaces: z.array(WorkspaceReadSchema),
});
