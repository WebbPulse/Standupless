/**
 * Schemas built from the generated ones for bodies that are a list of a
 * generated shape, a generated shape or null, a bare number, or a shape the
 * client assembles from generated ones.
 */

import { z } from 'zod';
import {
  AgentReadSchema,
  AgentWebhookReadSchema,
  ApiKeyReadSchema,
  ApprovedDomainReadSchema,
  ChannelReadSchema,
  ConnectedAppReadSchema,
  CustomEmojiReadSchema,
  CustomerFieldReadSchema,
  CustomerReadSchema,
  CustomerRequestReadSchema,
  CycleReadSchema,
  DashboardReadSchema,
  DiscordChannelReadSchema,
  DocumentSummaryReadSchema,
  DraftReadSchema,
  DocumentVersionReadSchema,
  FavoriteFolderReadSchema,
  FavoriteReadSchema,
  GitHubImportRepositoryReadSchema,
  GithubThreadTargetReadSchema,
  InitiativeReadSchema,
  InviteReadSchema,
  IssueDescriptionVersionReadSchema,
  IssueImportReadSchema,
  IssueReadSchema,
  IssueReminderReadSchema,
  IssueSyncReadSchema,
  JoinableWorkspaceReadSchema,
  InstallationReadSchema,
  LabelReadSchema,
  LinkReadSchema,
  MemberReadSchema,
  MilestoneReadSchema,
  ProjectLabelReadSchema,
  ProjectReadSchema,
  ProjectStatusReadSchema,
  ProjectUpdateCommentReadSchema,
  PullRequestHitReadSchema,
  ReactionGroupReadSchema,
  ReminderReadSchema,
  RepositoryReadSchema,
  SearchResultReadSchema,
  ShareLinkReadSchema,
  SlackChannelReadSchema,
  StatusReadSchema,
  TeamMemberReadSchema,
  TeamReadSchema,
  TeamSyncReadSchema,
  TransitionReadSchema,
  UpdateDraftReadSchema,
  ViewReadSchema,
  WebhookDeliveryReadSchema,
  WebhookEndpointReadSchema,
  WorkspaceConnectedAppReadSchema,
  WorkspaceExportReadSchema,
  WorkspaceReadSchema,
} from './schemas.generated';

/** A bare number. */
export const NumberSchema = z.number();

/** A list of `AgentRead`. */
export const AgentReadArraySchema = AgentReadSchema.array();

/** A `AgentWebhookRead`, or null. */
export const AgentWebhookReadNullableSchema = AgentWebhookReadSchema.nullable();

/** A list of `ApiKeyRead`. */
export const ApiKeyReadArraySchema = ApiKeyReadSchema.array();

/** A list of `ApprovedDomainRead`. */
export const ApprovedDomainReadArraySchema = ApprovedDomainReadSchema.array();

/** A list of `ChannelRead`. */
export const ChannelReadArraySchema = ChannelReadSchema.array();

/** A list of `ConnectedAppRead`. */
export const ConnectedAppReadArraySchema = ConnectedAppReadSchema.array();

/** A list of `CustomEmojiRead`. */
export const CustomEmojiReadArraySchema = CustomEmojiReadSchema.array();

/** A list of `CustomerFieldRead`. */
export const CustomerFieldReadArraySchema = CustomerFieldReadSchema.array();

/** A list of `CustomerRead`. */
export const CustomerReadArraySchema = CustomerReadSchema.array();

/** A list of `CustomerRequestRead`. */
export const CustomerRequestReadArraySchema = CustomerRequestReadSchema.array();

/** A list of `CycleRead`. */
export const CycleReadArraySchema = CycleReadSchema.array();

/** A list of `DashboardRead`. */
export const DashboardReadArraySchema = DashboardReadSchema.array();

/** A list of `DiscordChannelRead`. */
export const DiscordChannelReadArraySchema = DiscordChannelReadSchema.array();

/** A list of `DocumentSummaryRead`. */
export const DocumentSummaryReadArraySchema = DocumentSummaryReadSchema.array();

/** A list of `DocumentVersionRead`. */
export const DocumentVersionReadArraySchema = DocumentVersionReadSchema.array();

/** A list of `FavoriteFolderRead`. */
export const FavoriteFolderReadArraySchema = FavoriteFolderReadSchema.array();

/** A list of `FavoriteRead`. */
export const FavoriteReadArraySchema = FavoriteReadSchema.array();

/** A list of `GitHubImportRepositoryRead`. */
export const GitHubImportRepositoryReadArraySchema =
  GitHubImportRepositoryReadSchema.array();

/** A list of `GithubThreadTargetRead`. */
export const GithubThreadTargetReadArraySchema =
  GithubThreadTargetReadSchema.array();

/** A list of `InitiativeRead`. */
export const InitiativeReadArraySchema = InitiativeReadSchema.array();

/** A list of `InviteRead`. */
export const InviteReadArraySchema = InviteReadSchema.array();

/** A list of `IssueDescriptionVersionRead`. */
export const IssueDescriptionVersionReadArraySchema =
  IssueDescriptionVersionReadSchema.array();

/** A list of `DraftRead`. */
export const DraftReadArraySchema = DraftReadSchema.array();

/** A list of `IssueImportRead`. */
export const IssueImportReadArraySchema = IssueImportReadSchema.array();

/** A `IssueRead`, or null. */
export const IssueReadNullableSchema = IssueReadSchema.nullable();

/** A list of `IssueReminderRead`. */
export const IssueReminderReadArraySchema = IssueReminderReadSchema.array();

/** A `IssueSyncRead`, or null. */
export const IssueSyncReadNullableSchema = IssueSyncReadSchema.nullable();

/** A list of `JoinableWorkspaceRead`. */
export const JoinableWorkspaceReadArraySchema =
  JoinableWorkspaceReadSchema.array();

/** A list of `LabelRead`. */
export const LabelReadArraySchema = LabelReadSchema.array();

/** A list of `LinkRead`. */
export const LinkReadArraySchema = LinkReadSchema.array();

/** A list of `MemberRead`. */
export const MemberReadArraySchema = MemberReadSchema.array();

/** A list of `MilestoneRead`. */
export const MilestoneReadArraySchema = MilestoneReadSchema.array();

/** A list of `ProjectLabelRead`. */
export const ProjectLabelReadArraySchema = ProjectLabelReadSchema.array();

/** A list of `ProjectRead`. */
export const ProjectReadArraySchema = ProjectReadSchema.array();

/** A list of `ProjectStatusRead`. */
export const ProjectStatusReadArraySchema = ProjectStatusReadSchema.array();

/** A list of `ProjectUpdateCommentRead`. */
export const ProjectUpdateCommentReadArraySchema =
  ProjectUpdateCommentReadSchema.array();

/** A list of `PullRequestHitRead`. */
export const PullRequestHitReadArraySchema = PullRequestHitReadSchema.array();

/** A list of `ReactionGroupRead`. */
export const ReactionGroupReadArraySchema = ReactionGroupReadSchema.array();

/** A list of `ReminderRead`. */
export const ReminderReadArraySchema = ReminderReadSchema.array();

/** A list of `RepositoryRead`. */
export const RepositoryReadArraySchema = RepositoryReadSchema.array();

/** A list of `SearchResultRead`. */
export const SearchResultReadArraySchema = SearchResultReadSchema.array();

/** A list of `ShareLinkRead`. */
export const ShareLinkReadArraySchema = ShareLinkReadSchema.array();

/** A list of `SlackChannelRead`. */
export const SlackChannelReadArraySchema = SlackChannelReadSchema.array();

/** A list of `StatusRead`. */
export const StatusReadArraySchema = StatusReadSchema.array();

/** A list of `TeamMemberRead`. */
export const TeamMemberReadArraySchema = TeamMemberReadSchema.array();

/** A list of `TeamRead`. */
export const TeamReadArraySchema = TeamReadSchema.array();

/** A `TeamSyncRead`, or null. */
export const TeamSyncReadNullableSchema = TeamSyncReadSchema.nullable();

/** A list of `TransitionRead`. */
export const TransitionReadArraySchema = TransitionReadSchema.array();

/** A list of `ViewRead`. */
export const ViewReadArraySchema = ViewReadSchema.array();

/** A list of `WebhookDeliveryRead`. */
export const WebhookDeliveryReadArraySchema = WebhookDeliveryReadSchema.array();

/** A list of `WebhookEndpointRead`. */
export const WebhookEndpointReadArraySchema = WebhookEndpointReadSchema.array();

/** A list of `WorkspaceConnectedAppRead`. */
export const WorkspaceConnectedAppReadArraySchema =
  WorkspaceConnectedAppReadSchema.array();

/** A list of `WorkspaceExportRead`. */
export const WorkspaceExportReadArraySchema = WorkspaceExportReadSchema.array();

/** A list of `WorkspaceRead`. */
export const WorkspaceReadArraySchema = WorkspaceReadSchema.array();

/** A status tagged with the team it was read for, in a list that spans teams. */
export const ScopedStatusSchema = StatusReadSchema.extend({
  team_id: z.string().exactOptional(),
});

/** A label tagged with its team and label group, in a list that spans teams. */
export const ScopedLabelSchema = LabelReadSchema.extend({
  team_id: z.string().exactOptional(),
  group_name: z.string().exactOptional(),
});

/** Checks the GitHub installation state as the polled cache hands it back. */
export const InstallationStateSchema = z.discriminatedUnion('status', [
  z.object({
    status: z.literal('installed'),
    installation: InstallationReadSchema,
  }),
  z.object({ status: z.literal('not_installed') }),
  z.object({ status: z.literal('not_configured') }),
]);

/** A `UpdateDraftRead`, or null. */
export const UpdateDraftReadNullableSchema = UpdateDraftReadSchema.nullable();
