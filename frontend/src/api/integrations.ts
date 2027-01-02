/**
 * The integrations routes: the GitHub App install flow, the repositories an
 * installation can see, the pull requests linked to an issue, per team
 * transition rules, a team's issue sync link, and the outbound webhooks of a
 * workspace or of one team, with their delivery logs, the Slack and Discord
 * channels a team posts its notifications to, and the Slack App and Discord
 * App connections those channels can post through, and the GitLab groups and
 * projects whose merge requests link to issues.
 *
 * The routes GitHub, Slack and Discord themselves call are deliberately absent. The callback is a
 * browser redirect and the webhook receiver is called by GitHub, so neither is
 * ever reached from this application.
 */

import apiClient, { apiHostClient, isApiErrorWithStatus } from './client';
import { errorCode } from '../lib/errors';
import type {
  ChannelCreate,
  ChannelRead,
  ChannelTestRead,
  ChannelUpdate,
  DiscordChannelRead,
  DiscordConnectionRead,
  DiscordLinkRead,
  DiscordLinkUrlRead,
  EmailIntakeList,
  EmailIntakeRead,
  GithubInstallationRead,
  GitlabConnectionCreated,
  GitlabConnectionsRead,
  GitlabConnectionWrite,
  GithubIssueLinkRead,
  GithubLabelSetRead,
  GithubLabelSetWrite,
  GithubRepositoryRead,
  GithubThreadRead,
  GithubThreadTargetRead,
  GithubThreadWrite,
  InstallUrlRead,
  IssueSyncRead,
  SlackChannelRead,
  SlackConnectionRead,
  SlackIntakeRead,
  SlackIntakeWrite,
  SlackStatusPostsRead,
  SlackStatusPostsWrite,
  SlackLinkRead,
  TeamSyncRead,
  TeamSyncWrite,
  TransitionCreate,
  TransitionRead,
  TransitionSet,
  TransitionUpdate,
  WebhookDeliveryRead,
  WebhookEndpointCreate,
  WebhookEndpointRead,
  WebhookEndpointUpdate,
  WorkspaceChannelCreate,
  WorkspaceChannelUpdate,
} from '../types/Api';
import {
  ChannelReadSchema,
  ChannelTestReadSchema,
  CursorPage_IssueLinkRead_Schema,
  DiscordConnectionReadSchema,
  DiscordLinkReadSchema,
  DiscordLinkUrlReadSchema,
  EmailIntakeListSchema,
  EmailIntakeReadSchema,
  GithubThreadReadSchema,
  GitlabConnectionCreatedSchema,
  GitlabConnectionsReadSchema,
  InstallUrlReadSchema,
  InstallationReadSchema,
  IssueSyncReadSchema,
  LabelSetReadSchema,
  RepositoryReadSchema,
  SlackConnectionReadSchema,
  SlackIntakeReadSchema,
  SlackLinkReadSchema,
  SlackStatusPostsReadSchema,
  TeamSyncReadSchema,
  TransitionReadSchema,
  WebhookDeliveryReadSchema,
  WebhookEndpointReadSchema,
} from './schemas.generated';
import {
  ChannelReadArraySchema,
  DiscordChannelReadArraySchema,
  GithubThreadTargetReadArraySchema,
  RepositoryReadArraySchema,
  SlackChannelReadArraySchema,
  TransitionReadArraySchema,
  WebhookDeliveryReadArraySchema,
  WebhookEndpointReadArraySchema,
} from './derivedSchemas';

/** The route the install URL is minted on. */
export const installUrlPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/github/install-url`;

/** The route the installation is read and removed through. */
export const installationPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/github/installation`;

/** The route the installation's repositories are listed on. */
export const repositoriesPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/github/repositories`;

/** The route one repository is pinned to a team through. */
export const repositoryPath = (
  workspaceId: string,
  repositoryId: string
): string => `${repositoriesPath(workspaceId)}/${repositoryId}`;

/** The route one issue's linked pull requests are read from. */
export const issueLinksPath = (workspaceId: string, issueId: string): string =>
  `/workspaces/${workspaceId}/issues/${issueId}/github-links`;

/** The route a team's transition rules are listed and created on. */
export const transitionsPath = (workspaceId: string, teamId: string): string =>
  `/workspaces/${workspaceId}/teams/${teamId}/github-transitions`;

/** The route one transition rule is edited and deleted through. */
export const transitionPath = (
  workspaceId: string,
  teamId: string,
  transitionId: string
): string => `${transitionsPath(workspaceId, teamId)}/${transitionId}`;

/** The route a team's issue sync link is read, set and removed through. */
export const teamSyncPath = (workspaceId: string, teamId: string): string =>
  `/workspaces/${workspaceId}/teams/${teamId}/github-sync`;

/** The route a team's create by email addresses are read and changed through. */
export const emailIntakePath = (workspaceId: string, teamId: string): string =>
  `/workspaces/${workspaceId}/teams/${teamId}/email-intake`;

/** The route the GitHub issue one issue mirrors is read from. */
export const issueSyncPath = (workspaceId: string, issueId: string): string =>
  `/workspaces/${workspaceId}/issues/${issueId}/github-sync`;

/**
 * Whose webhooks a call reads or writes: the whole workspace, which sees every
 * webhook including team scoped ones, or one team, which sees only its own.
 */
export interface WebhookScope {
  workspaceId: string;
  teamId: string | null;
}

/** The route a scope's webhooks are listed and created on. */
export const webhooksPath = (scope: WebhookScope): string =>
  scope.teamId === null
    ? `/workspaces/${scope.workspaceId}/webhooks`
    : `/workspaces/${scope.workspaceId}/teams/${scope.teamId}/webhooks`;

/**
 * The route a team's Slack and Discord channels are listed and added on, or
 * the workspace's own channels when there is no team.
 */
export const channelsPath = (
  workspaceId: string,
  teamId: string | null
): string =>
  teamId === null
    ? `/workspaces/${workspaceId}/webhooks/channels`
    : `/workspaces/${workspaceId}/teams/${teamId}/webhooks/channels`;

/** The route a workspace's Slack App connection is read and removed on. */
export const slackConnectionPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/slack`;

/** The route that mints the Slack App install link. */
export const slackInstallUrlPath = (workspaceId: string): string =>
  `${slackConnectionPath(workspaceId)}/install-url`;

/** The route the caller's own Slack direct message link is read, made and removed on. */
export const slackLinkPath = (workspaceId: string): string =>
  `${slackConnectionPath(workspaceId)}/me`;

/** The route listing the Slack channels a team, or the workspace, can pick for the bot to post to. */
export const slackChannelsPath = (
  workspaceId: string,
  teamId: string | null
): string =>
  teamId === null
    ? `${slackConnectionPath(workspaceId)}/channels`
    : `/workspaces/${workspaceId}/teams/${teamId}/webhooks/slack-channels`;

/** The route a team's Slack emoji reaction intake is read and changed through. */
export const slackIntakePath = (workspaceId: string, teamId: string): string =>
  `/workspaces/${workspaceId}/teams/${teamId}/webhooks/slack-intake`;

/** The route a team's Slack status posts switch is read and changed through. */
export const slackStatusPostsPath = (
  workspaceId: string,
  teamId: string
): string =>
  `/workspaces/${workspaceId}/teams/${teamId}/webhooks/slack-status-posts`;

/** The route a workspace's Discord App connection is read and removed on. */
export const discordConnectionPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/discord`;

/** The route a workspace's GitLab connections are listed and created on. */
export const gitlabConnectionsPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/gitlab/connections`;

/** The route one GitLab connection is removed on. */
export const gitlabConnectionPath = (
  workspaceId: string,
  connectionId: string
): string => `${gitlabConnectionsPath(workspaceId)}/${connectionId}`;

/** The route that replaces one GitLab connection's webhook secret. */
export const gitlabRotatePath = (
  workspaceId: string,
  connectionId: string
): string => `${gitlabConnectionPath(workspaceId, connectionId)}/rotate-secret`;

/** The route that mints the Discord App install link. */
export const discordInstallUrlPath = (workspaceId: string): string =>
  `${discordConnectionPath(workspaceId)}/install-url`;

/** The route the caller's own Discord direct message link is read and removed on. */
export const discordLinkPath = (workspaceId: string): string =>
  `${discordConnectionPath(workspaceId)}/me`;

/** The route that mints the consent link the caller follows to link their Discord account. */
export const discordLinkUrlPath = (workspaceId: string): string =>
  `${discordLinkPath(workspaceId)}/link-url`;

/** The route listing the Discord channels a team, or the workspace, can pick for the bot to post to. */
export const discordChannelsPath = (
  workspaceId: string,
  teamId: string | null
): string =>
  teamId === null
    ? `${discordConnectionPath(workspaceId)}/channels`
    : `/workspaces/${workspaceId}/teams/${teamId}/webhooks/discord-channels`;

/** The route one team or workspace channel is edited and deleted through. */
export const channelPath = (
  workspaceId: string,
  teamId: string | null,
  channelId: string
): string => `${channelsPath(workspaceId, teamId)}/${channelId}`;

/** The route a team or workspace channel's test message is sent through. */
export const channelTestPath = (
  workspaceId: string,
  teamId: string | null,
  channelId: string
): string => `${channelPath(workspaceId, teamId, channelId)}/test`;

/** The route one webhook is edited and deleted through. */
export const webhookPath = (scope: WebhookScope, webhookId: string): string =>
  `${webhooksPath(scope)}/${webhookId}`;

/** The route a webhook's secret is rotated on. */
export const webhookRotatePath = (
  scope: WebhookScope,
  webhookId: string
): string => `${webhookPath(scope, webhookId)}/rotate`;

/** The route a webhook's delivery log is read from. */
export const webhookDeliveriesPath = (
  scope: WebhookScope,
  webhookId: string
): string => `${webhookPath(scope, webhookId)}/deliveries`;

/** The route a test ping is sent through. */
export const webhookPingPath = (
  scope: WebhookScope,
  webhookId: string
): string => `${webhookPath(scope, webhookId)}/ping`;

/** The route one delivery is sent again through. */
export const webhookRedeliverPath = (
  scope: WebhookScope,
  webhookId: string,
  deliveryId: string
): string =>
  `${webhookDeliveriesPath(scope, webhookId)}/${deliveryId}/redeliver`;

const signalOptions = (
  signal?: AbortSignal
): { signal: AbortSignal } | undefined =>
  signal === undefined ? undefined : { signal };

/**
 * Mints the URL a workspace admin is sent to in order to install the App. The
 * signed state inside it expires, so it is fetched when the button is shown
 * rather than held.
 */
export const getInstallUrl = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<InstallUrlRead> => {
  const response = await apiHostClient.get<InstallUrlRead>(
    installUrlPath(workspaceId),
    { ...signalOptions(signal), parse: InstallUrlReadSchema }
  );
  return response.data;
};

/**
 * What reading the installation settled on. A 404 and a NOT_CONFIGURED are
 * both ordinary resting states rather than failures, and telling them apart is
 * what lets the settings page say which one it is and stop asking. Anything
 * else throws, because a settings page must not render "not installed" at a
 * caller who simply cannot look, or at a workspace whose read is timing out.
 */
export type InstallationState =
  | { status: 'installed'; installation: GithubInstallationRead }
  | { status: 'not_installed' }
  | { status: 'not_configured' };

/**
 * Reads the workspace's installation. The 404 the route answers when the App is
 * not installed becomes `not_installed`, and the 409 NOT_CONFIGURED it answers
 * when the App credentials are absent from the environment becomes
 * `not_configured`, as does the 503 an older backend answered. Both
 * are settled answers: re-asking cannot change either until someone acts, which
 * is why the caller stops polling on them instead of retrying every 30 seconds.
 *
 * A 403, or a 404 from being outside the workspace, still throws.
 */
export const readInstallation = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<InstallationState> => {
  try {
    const response = await apiClient.get<GithubInstallationRead>(
      installationPath(workspaceId),
      { ...signalOptions(signal), parse: InstallationReadSchema }
    );
    const installation = response.data ?? null;
    return installation === null
      ? { status: 'not_installed' }
      : { status: 'installed', installation };
  } catch (error) {
    if (isApiErrorWithStatus(error) && error.status === 404) {
      return { status: 'not_installed' };
    }
    if (
      isApiErrorWithStatus(error) &&
      (error.status === 409 || error.status === 503) &&
      errorCode(error) === 'NOT_CONFIGURED'
    ) {
      return { status: 'not_configured' };
    }
    throw error;
  }
};

/**
 * Reads the workspace's installation, or null when the App is not installed.
 * Kept as the plain shape for callers that only need the installation itself;
 * `readInstallation` is what the settings page uses, because it needs to tell a
 * missing installation apart from an unconfigured environment.
 */
export const getInstallation = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<GithubInstallationRead | null> => {
  const state = await readInstallation(workspaceId, signal);
  return state.status === 'installed' ? state.installation : null;
};

/**
 * Forgets the installation on this side. The App itself is uninstalled in
 * GitHub, which this cannot do on the workspace's behalf, so the settings page
 * links there as well.
 */
export const deleteInstallation = async (
  workspaceId: string
): Promise<void> => {
  await apiClient.delete(installationPath(workspaceId));
};

/** Lists the repositories the installation can see. */
export const listRepositories = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<GithubRepositoryRead[]> => {
  const response = await apiClient.get<GithubRepositoryRead[]>(
    repositoriesPath(workspaceId),
    { ...signalOptions(signal), parse: RepositoryReadArraySchema }
  );
  return Array.isArray(response.data) ? response.data : [];
};

/**
 * Pins a repository to one team, or to every team with null. Pinning is
 * what stops a branch naming an issue key of a team the repository has
 * nothing to do with.
 */
export const linkRepository = async (
  workspaceId: string,
  repositoryId: string,
  teamId: string | null
): Promise<GithubRepositoryRead> => {
  const response = await apiClient.patch<GithubRepositoryRead>(
    repositoryPath(workspaceId, repositoryId),
    { team_id: teamId },
    { parse: RepositoryReadSchema }
  );
  return response.data;
};

/**
 * Turns the workspace label set on or off. While it is on, every workspace
 * label is kept on every repository the App can see, except a repository a
 * team already syncs labels with.
 */
export const setLabelSet = async (
  workspaceId: string,
  body: GithubLabelSetWrite
): Promise<GithubLabelSetRead> => {
  const response = await apiClient.put<GithubLabelSetRead>(
    `${installationPath(workspaceId)}/label-set`,
    body,
    { parse: LabelSetReadSchema }
  );
  return response.data;
};

/** Lists the pull requests linked to one issue, newest first. */
export const listIssueLinks = async (
  workspaceId: string,
  issueId: string,
  query: { cursor?: string; limit?: number } = {},
  signal?: AbortSignal
): Promise<{ items: GithubIssueLinkRead[]; next_cursor: string | null }> => {
  const response = await apiClient.get<{
    items: GithubIssueLinkRead[];
    next_cursor: string | null;
  }>(issueLinksPath(workspaceId, issueId), {
    query: { ...query },
    ...signalOptions(signal),
    parse: CursorPage_IssueLinkRead_Schema,
  });
  const body = response.data;
  return {
    items: Array.isArray(body?.items) ? body.items : [],
    next_cursor: body?.next_cursor ?? null,
  };
};

/**
 * Lists a team's transition rules. A team that has configured none gets
 * the defaults back, marked `is_default`, so the settings page can show what
 * would happen without pretending rows exist.
 */
export const listTransitions = async (
  workspaceId: string,
  teamId: string,
  signal?: AbortSignal
): Promise<TransitionRead[]> => {
  const response = await apiClient.get<TransitionRead[]>(
    transitionsPath(workspaceId, teamId),
    { ...signalOptions(signal), parse: TransitionReadArraySchema }
  );
  return Array.isArray(response.data) ? response.data : [];
};

/** Creates one transition rule. */
export const createTransition = async (
  workspaceId: string,
  teamId: string,
  payload: TransitionCreate
): Promise<TransitionRead> => {
  const response = await apiClient.post<TransitionRead>(
    transitionsPath(workspaceId, teamId),
    payload,
    { parse: TransitionReadSchema }
  );
  return response.data;
};

/** Changes the status one transition rule moves to. */
export const updateTransition = async (
  workspaceId: string,
  teamId: string,
  transitionId: string,
  payload: TransitionUpdate
): Promise<TransitionRead> => {
  const response = await apiClient.patch<TransitionRead>(
    transitionPath(workspaceId, teamId, transitionId),
    payload,
    { parse: TransitionReadSchema }
  );
  return response.data;
};

/** Replaces a team's whole rule set and answers the effective rules. */
export const replaceTransitions = async (
  workspaceId: string,
  teamId: string,
  payload: TransitionSet
): Promise<TransitionRead[]> => {
  const response = await apiClient.put<TransitionRead[]>(
    transitionsPath(workspaceId, teamId),
    payload,
    { parse: TransitionReadArraySchema }
  );
  return Array.isArray(response.data) ? response.data : [];
};

/** Removes one transition rule. */
export const deleteTransition = async (
  workspaceId: string,
  teamId: string,
  transitionId: string
): Promise<void> => {
  await apiClient.delete(transitionPath(workspaceId, teamId, transitionId));
};

/**
 * Reads a team's issue sync link, or null when the team syncs with no
 * repository. The 404 is the resting state, not a failure.
 */
export const getTeamSync = async (
  workspaceId: string,
  teamId: string,
  signal?: AbortSignal
): Promise<TeamSyncRead | null> => {
  try {
    const response = await apiClient.get<TeamSyncRead>(
      teamSyncPath(workspaceId, teamId),
      { ...signalOptions(signal), parse: TeamSyncReadSchema }
    );
    return response.data ?? null;
  } catch (error) {
    if (isApiErrorWithStatus(error) && error.status === 404) return null;
    throw error;
  }
};

/**
 * Links a team to a repository, or changes the link. A repository another team
 * already syncs with answers 409.
 */
export const putTeamSync = async (
  workspaceId: string,
  teamId: string,
  payload: TeamSyncWrite
): Promise<TeamSyncRead> => {
  const response = await apiClient.put<TeamSyncRead>(
    teamSyncPath(workspaceId, teamId),
    payload,
    { parse: TeamSyncReadSchema }
  );
  return response.data;
};

/** Stops a team syncing. Issues already mirrored keep their content. */
export const deleteTeamSync = async (
  workspaceId: string,
  teamId: string
): Promise<void> => {
  await apiClient.delete(teamSyncPath(workspaceId, teamId));
};

/** Reads a team's live create by email addresses, its own and its templates'. */
export const getEmailIntake = async (
  workspaceId: string,
  teamId: string,
  signal?: AbortSignal
): Promise<EmailIntakeList> => {
  const response = await apiClient.get<EmailIntakeList>(
    emailIntakePath(workspaceId, teamId),
    { ...signalOptions(signal), parse: EmailIntakeListSchema }
  );
  return response.data;
};

/**
 * Turns the team's address, or one template's, on. An address already on is
 * answered unchanged, and a deployment with no intake domain answers 409.
 */
export const enableEmailIntake = async (
  workspaceId: string,
  teamId: string,
  templateId: string | null = null
): Promise<EmailIntakeRead> => {
  const response = await apiClient.put<EmailIntakeRead>(
    emailIntakePath(workspaceId, teamId),
    templateId === null ? {} : { template_id: templateId },
    { parse: EmailIntakeReadSchema }
  );
  return response.data;
};

/** Gives a live address a fresh token, so mail to the old one is dropped. */
export const regenerateEmailIntake = async (
  workspaceId: string,
  teamId: string,
  templateId: string | null = null
): Promise<EmailIntakeRead> => {
  const response = await apiClient.post<EmailIntakeRead>(
    `${emailIntakePath(workspaceId, teamId)}/regenerate`,
    templateId === null ? {} : { template_id: templateId },
    { parse: EmailIntakeReadSchema }
  );
  return response.data;
};

/** Turns the team's address, or one template's, off. */
export const disableEmailIntake = async (
  workspaceId: string,
  teamId: string,
  templateId: string | null = null
): Promise<void> => {
  await apiClient.delete(
    emailIntakePath(workspaceId, teamId),
    templateId === null ? undefined : { query: { template_id: templateId } }
  );
};

/** Reads the GitHub issue one issue mirrors, or null when it mirrors none. */
export const getIssueSync = async (
  workspaceId: string,
  issueId: string,
  signal?: AbortSignal
): Promise<IssueSyncRead | null> => {
  try {
    const response = await apiClient.get<IssueSyncRead>(
      issueSyncPath(workspaceId, issueId),
      { ...signalOptions(signal), parse: IssueSyncReadSchema }
    );
    return response.data ?? null;
  } catch (error) {
    if (isApiErrorWithStatus(error) && error.status === 404) return null;
    throw error;
  }
};

/** The route an issue's thread sync targets are listed on. */
export const threadTargetsPath = (
  workspaceId: string,
  issueId: string
): string => `${issueSyncPath(workspaceId, issueId)}/thread-targets`;

/** The route one root comment's thread sync is set and removed through. */
export const threadSyncPath = (
  workspaceId: string,
  issueId: string,
  commentId: string
): string => `${issueSyncPath(workspaceId, issueId)}/threads/${commentId}`;

/** Lists the linked pull requests and GitHub issue a thread may be synced to. */
export const listThreadTargets = async (
  workspaceId: string,
  issueId: string,
  signal?: AbortSignal
): Promise<GithubThreadTargetRead[]> => {
  const response = await apiClient.get<GithubThreadTargetRead[]>(
    threadTargetsPath(workspaceId, issueId),
    { ...signalOptions(signal), parse: GithubThreadTargetReadArraySchema }
  );
  return Array.isArray(response.data) ? response.data : [];
};

/** Syncs one root comment's thread to a linked pull request or GitHub issue. */
export const syncThread = async (
  workspaceId: string,
  issueId: string,
  commentId: string,
  payload: GithubThreadWrite
): Promise<GithubThreadRead> => {
  const response = await apiClient.put<GithubThreadRead>(
    threadSyncPath(workspaceId, issueId, commentId),
    payload,
    { parse: GithubThreadReadSchema }
  );
  return response.data;
};

/** Stops mirroring one thread. Comments already copied stay on both sides. */
export const unsyncThread = async (
  workspaceId: string,
  issueId: string,
  commentId: string
): Promise<GithubThreadRead> => {
  const response = await apiClient.delete<GithubThreadRead>(
    threadSyncPath(workspaceId, issueId, commentId),
    { parse: GithubThreadReadSchema }
  );
  return response.data;
};

/** Lists a scope's webhooks, without any secret. */
export const listWebhooks = async (
  scope: WebhookScope,
  signal?: AbortSignal
): Promise<WebhookEndpointRead[]> => {
  const response = await apiClient.get<WebhookEndpointRead[]>(
    webhooksPath(scope),
    { ...signalOptions(signal), parse: WebhookEndpointReadArraySchema }
  );
  return Array.isArray(response.data) ? response.data : [];
};

/**
 * Registers a webhook. The response carries `secret` and nothing ever will
 * again, so a caller that drops it has lost it. A private or non https URL is
 * refused with a 422, and a workspace already holding the maximum with a 409.
 */
export const createWebhook = async (
  scope: WebhookScope,
  payload: WebhookEndpointCreate
): Promise<WebhookEndpointRead> => {
  const response = await apiClient.post<WebhookEndpointRead>(
    webhooksPath(scope),
    payload,
    { parse: WebhookEndpointReadSchema }
  );
  return response.data;
};

/** Edits a webhook's URL, label, resource types, team or enabled flag. */
export const updateWebhook = async (
  scope: WebhookScope,
  webhookId: string,
  payload: WebhookEndpointUpdate
): Promise<WebhookEndpointRead> => {
  const response = await apiClient.patch<WebhookEndpointRead>(
    webhookPath(scope, webhookId),
    payload,
    { parse: WebhookEndpointReadSchema }
  );
  return response.data;
};

/**
 * Mints a new secret for a webhook. There is no overlap window, so a receiver
 * that has not been updated starts failing verification at once.
 */
export const rotateWebhookSecret = async (
  scope: WebhookScope,
  webhookId: string
): Promise<WebhookEndpointRead> => {
  const response = await apiClient.post<WebhookEndpointRead>(
    webhookRotatePath(scope, webhookId),
    {},
    { parse: WebhookEndpointReadSchema }
  );
  return response.data;
};

/** Stops delivering to a webhook and forgets it. */
export const deleteWebhook = async (
  scope: WebhookScope,
  webhookId: string
): Promise<void> => {
  await apiClient.delete(webhookPath(scope, webhookId));
};

/** Lists a webhook's most recent deliveries, newest first. */
export const listWebhookDeliveries = async (
  scope: WebhookScope,
  webhookId: string,
  signal?: AbortSignal
): Promise<WebhookDeliveryRead[]> => {
  const response = await apiClient.get<WebhookDeliveryRead[]>(
    webhookDeliveriesPath(scope, webhookId),
    { ...signalOptions(signal), parse: WebhookDeliveryReadArraySchema }
  );
  return Array.isArray(response.data) ? response.data : [];
};

/**
 * Sends a test ping and waits for it, so the delivery that comes back already
 * carries the receiver's answer.
 */
export const pingWebhook = async (
  scope: WebhookScope,
  webhookId: string
): Promise<WebhookDeliveryRead> => {
  const response = await apiClient.post<WebhookDeliveryRead>(
    webhookPingPath(scope, webhookId),
    {},
    { parse: WebhookDeliveryReadSchema }
  );
  return response.data;
};

/**
 * Sends one delivery's payload again as a new delivery, which names the
 * original in `redelivery_of`.
 */
export const redeliverWebhookDelivery = async (
  scope: WebhookScope,
  webhookId: string,
  deliveryId: string
): Promise<WebhookDeliveryRead> => {
  const response = await apiClient.post<WebhookDeliveryRead>(
    webhookRedeliverPath(scope, webhookId, deliveryId),
    {},
    { parse: WebhookDeliveryReadSchema }
  );
  return response.data;
};

/** Lists a team's Slack and Discord channels, or the workspace's own with no team, oldest first. */
export const listChannels = async (
  workspaceId: string,
  teamId: string | null,
  signal?: AbortSignal
): Promise<ChannelRead[]> => {
  const response = await apiClient.get<ChannelRead[]>(
    channelsPath(workspaceId, teamId),
    { ...signalOptions(signal), parse: ChannelReadArraySchema }
  );
  return Array.isArray(response.data) ? response.data : [];
};

/**
 * Adds a channel. A URL that is not a Slack or Discord incoming webhook is
 * refused with a 422, and a team already holding the maximum with a 409.
 */
export const createChannel = async (
  workspaceId: string,
  teamId: string | null,
  payload: ChannelCreate | WorkspaceChannelCreate
): Promise<ChannelRead> => {
  const response = await apiClient.post<ChannelRead>(
    channelsPath(workspaceId, teamId),
    payload,
    { parse: ChannelReadSchema }
  );
  return response.data;
};

/** Edits a channel's URL, label, events or enabled flag, or a workspace channel's teams. */
export const updateChannel = async (
  workspaceId: string,
  teamId: string | null,
  channelId: string,
  payload: ChannelUpdate | WorkspaceChannelUpdate
): Promise<ChannelRead> => {
  const response = await apiClient.patch<ChannelRead>(
    channelPath(workspaceId, teamId, channelId),
    payload,
    { parse: ChannelReadSchema }
  );
  return response.data;
};

/** Removes a channel. */
export const deleteChannel = async (
  workspaceId: string,
  teamId: string | null,
  channelId: string
): Promise<void> => {
  await apiClient.delete(channelPath(workspaceId, teamId, channelId));
};

/** Posts a test message to a channel and says whether it landed. */
export const testChannel = async (
  workspaceId: string,
  teamId: string | null,
  channelId: string
): Promise<ChannelTestRead> => {
  const response = await apiClient.post<ChannelTestRead>(
    channelTestPath(workspaceId, teamId, channelId),
    {},
    { parse: ChannelTestReadSchema }
  );
  return response.data;
};

/** Whether this environment offers the Slack App and whether the workspace installed it. */
export const getSlackConnection = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<SlackConnectionRead> => {
  const response = await apiClient.get<SlackConnectionRead>(
    slackConnectionPath(workspaceId),
    { ...signalOptions(signal), parse: SlackConnectionReadSchema }
  );
  return response.data;
};

/**
 * Mints the link that adds the Slack App, returning to the team it was started
 * from, or to the workspace integrations page without one. The signed state
 * inside it expires, so it is fetched on the click.
 */
export const getSlackInstallUrl = async (
  workspaceId: string,
  teamId?: string
): Promise<InstallUrlRead> => {
  const response = await apiHostClient.get<InstallUrlRead>(
    slackInstallUrlPath(workspaceId),
    {
      ...(teamId === undefined ? undefined : { query: { team_id: teamId } }),
      parse: InstallUrlReadSchema,
    }
  );
  return response.data;
};

/** Removes the Slack App from the workspace, which turns off the channels that posted through it. */
export const deleteSlackConnection = async (
  workspaceId: string
): Promise<void> => {
  await apiClient.delete(slackConnectionPath(workspaceId));
};

/** Whether the caller's personal notifications reach their Slack direct messages in this workspace. */
export const getSlackLink = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<SlackLinkRead> => {
  const response = await apiClient.get<SlackLinkRead>(
    slackLinkPath(workspaceId),
    { ...signalOptions(signal), parse: SlackLinkReadSchema }
  );
  return response.data;
};

/**
 * Links the caller to the Slack account holding their confirmed email in the
 * installed Slack workspace, replacing an earlier or broken link.
 */
export const linkSlack = async (
  workspaceId: string
): Promise<SlackLinkRead> => {
  const response = await apiClient.put<SlackLinkRead>(
    slackLinkPath(workspaceId),
    {},
    { parse: SlackLinkReadSchema }
  );
  return response.data;
};

/** Stops the caller's Slack direct messages in this workspace. */
export const unlinkSlack = async (workspaceId: string): Promise<void> => {
  await apiClient.delete(slackLinkPath(workspaceId));
};

/** Lists the Slack channels the installed bot can post to, for the channel picker. */
export const listSlackChannels = async (
  workspaceId: string,
  teamId: string | null,
  signal?: AbortSignal
): Promise<SlackChannelRead[]> => {
  const response = await apiClient.get<SlackChannelRead[]>(
    slackChannelsPath(workspaceId, teamId),
    { ...signalOptions(signal), parse: SlackChannelReadArraySchema }
  );
  return Array.isArray(response.data) ? response.data : [];
};

/** Reads the emoji and channels that file Slack messages into a team. */
export const getSlackIntake = async (
  workspaceId: string,
  teamId: string,
  signal?: AbortSignal
): Promise<SlackIntakeRead> => {
  const response = await apiClient.get<SlackIntakeRead>(
    slackIntakePath(workspaceId, teamId),
    { ...signalOptions(signal), parse: SlackIntakeReadSchema }
  );
  return response.data;
};

/**
 * Turns emoji reaction intake on for a team, or changes its emoji or channels.
 * Answers 409 while Slack is not connected or another team already files the
 * same emoji in one of the channels.
 */
export const saveSlackIntake = async (
  workspaceId: string,
  teamId: string,
  payload: SlackIntakeWrite
): Promise<SlackIntakeRead> => {
  const response = await apiClient.put<SlackIntakeRead>(
    slackIntakePath(workspaceId, teamId),
    payload,
    { parse: SlackIntakeReadSchema }
  );
  return response.data;
};

/** Turns a team's emoji reaction intake off. */
export const disableSlackIntake = async (
  workspaceId: string,
  teamId: string
): Promise<void> => {
  await apiClient.delete(slackIntakePath(workspaceId, teamId));
};

/** Whether a team posts status changes into the Slack threads its issues came from, and takes private asks. */
export const getSlackStatusPosts = async (
  workspaceId: string,
  teamId: string,
  signal?: AbortSignal
): Promise<SlackStatusPostsRead> => {
  const response = await apiClient.get<SlackStatusPostsRead>(
    slackStatusPostsPath(workspaceId, teamId),
    { ...signalOptions(signal), parse: SlackStatusPostsReadSchema }
  );
  return response.data;
};

/** Turns a team's status posts into paired Slack threads, or its private asks, on or off. */
export const saveSlackStatusPosts = async (
  workspaceId: string,
  teamId: string,
  payload: SlackStatusPostsWrite
): Promise<SlackStatusPostsRead> => {
  const response = await apiClient.put<SlackStatusPostsRead>(
    slackStatusPostsPath(workspaceId, teamId),
    payload,
    { parse: SlackStatusPostsReadSchema }
  );
  return response.data;
};

/** Whether this environment offers the Discord App and whether the workspace installed it. */
export const getDiscordConnection = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<DiscordConnectionRead> => {
  const response = await apiClient.get<DiscordConnectionRead>(
    discordConnectionPath(workspaceId),
    { ...signalOptions(signal), parse: DiscordConnectionReadSchema }
  );
  return response.data;
};

/**
 * Mints the link that adds the Discord App to a server, returning to the team it
 * was started from, or to the workspace integrations page without one. The
 * signed state inside it expires, so it is fetched on the click.
 */
export const getDiscordInstallUrl = async (
  workspaceId: string,
  teamId?: string
): Promise<InstallUrlRead> => {
  const response = await apiHostClient.get<InstallUrlRead>(
    discordInstallUrlPath(workspaceId),
    {
      ...(teamId === undefined ? undefined : { query: { team_id: teamId } }),
      parse: InstallUrlReadSchema,
    }
  );
  return response.data;
};

/** Takes the Discord App out of the workspace's server, which turns off the channels that posted through it. */
export const deleteDiscordConnection = async (
  workspaceId: string
): Promise<void> => {
  await apiClient.delete(discordConnectionPath(workspaceId));
};

/** Whether the caller's own Discord account is linked for direct messages, and why it stopped if it did. */
export const getDiscordLink = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<DiscordLinkRead> => {
  const response = await apiClient.get<DiscordLinkRead>(
    discordLinkPath(workspaceId),
    { ...signalOptions(signal), parse: DiscordLinkReadSchema }
  );
  return response.data;
};

/**
 * Mints the Discord consent link that links the caller's Discord account. It
 * asks Discord only for `identify` and returns to notification settings.
 */
export const getDiscordLinkUrl = async (
  workspaceId: string
): Promise<DiscordLinkUrlRead> => {
  const response = await apiHostClient.get<DiscordLinkUrlRead>(
    discordLinkUrlPath(workspaceId),
    { parse: DiscordLinkUrlReadSchema }
  );
  return response.data;
};

/** Stops the caller's Discord direct messages in this workspace and forgets their Discord account. */
export const unlinkDiscord = async (workspaceId: string): Promise<void> => {
  await apiClient.delete(discordLinkPath(workspaceId));
};

/** Lists the Discord channels the installed bot can post to, for the channel picker. */
export const listDiscordChannels = async (
  workspaceId: string,
  teamId: string | null,
  signal?: AbortSignal
): Promise<DiscordChannelRead[]> => {
  const response = await apiClient.get<DiscordChannelRead[]>(
    discordChannelsPath(workspaceId, teamId),
    { ...signalOptions(signal), parse: DiscordChannelReadArraySchema }
  );
  return Array.isArray(response.data) ? response.data : [];
};

/** Whether GitLab can be connected here, and every group or project this workspace is connected to. */
export const listGitlabConnections = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<GitlabConnectionsRead> => {
  const response = await apiClient.get<GitlabConnectionsRead>(
    gitlabConnectionsPath(workspaceId),
    { ...signalOptions(signal), parse: GitlabConnectionsReadSchema }
  );
  return response.data;
};

/**
 * Connects one GitLab group or project. The server checks the token against
 * GitLab first, and the answer carries the webhook secret, which nothing can
 * read again.
 */
export const createGitlabConnection = async (
  workspaceId: string,
  body: GitlabConnectionWrite
): Promise<GitlabConnectionCreated> => {
  const response = await apiClient.post<GitlabConnectionCreated>(
    gitlabConnectionsPath(workspaceId),
    body,
    { parse: GitlabConnectionCreatedSchema }
  );
  return response.data;
};

/** Replaces a GitLab connection's webhook secret, answering the new one once. */
export const rotateGitlabSecret = async (
  workspaceId: string,
  connectionId: string
): Promise<GitlabConnectionCreated> => {
  const response = await apiClient.post<GitlabConnectionCreated>(
    gitlabRotatePath(workspaceId, connectionId),
    {},
    { parse: GitlabConnectionCreatedSchema }
  );
  return response.data;
};

/** Removes a GitLab connection and its stored token; links already made stay. */
export const deleteGitlabConnection = async (
  workspaceId: string,
  connectionId: string
): Promise<void> => {
  await apiClient.delete(gitlabConnectionPath(workspaceId, connectionId));
};
