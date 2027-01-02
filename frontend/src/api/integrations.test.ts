/**
 * The integrations contract the frontend depends on: the install URL fetched
 * rather than held, a missing installation read as null without swallowing a
 * real authorization failure, the repository pin sent as an explicit null to
 * clear it, the transitions routes, the webhook routes in both the workspace
 * and the team scope, the issue links page shape, and the Slack App connection
 * with its channel list and the team it returns to, and the GitLab connection
 * routes.
 * Each is pinned because a wrong path, verb or parameter name type-checks
 * identically and fails only against a live backend.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  channelPath,
  channelTestPath,
  channelsPath,
  createChannel,
  createTransition,
  createWebhook,
  deleteInstallation,
  deleteChannel,
  deleteSlackConnection,
  deleteTransition,
  deleteWebhook,
  discordChannelsPath,
  createGitlabConnection,
  deleteGitlabConnection,
  getInstallUrl,
  getInstallation,
  gitlabConnectionPath,
  gitlabConnectionsPath,
  gitlabRotatePath,
  listGitlabConnections,
  rotateGitlabSecret,
  getSlackConnection,
  getSlackLink,
  getDiscordLink,
  getDiscordLinkUrl,
  discordLinkPath,
  discordLinkUrlPath,
  unlinkDiscord,
  getSlackInstallUrl,
  installUrlPath,
  installationPath,
  issueLinksPath,
  linkRepository,
  linkSlack,
  listChannels,
  listIssueLinks,
  listRepositories,
  listSlackChannels,
  listTransitions,
  listWebhookDeliveries,
  listWebhooks,
  pingWebhook,
  readInstallation,
  redeliverWebhookDelivery,
  repositoriesPath,
  replaceTransitions,
  repositoryPath,
  rotateWebhookSecret,
  setLabelSet,
  slackChannelsPath,
  slackConnectionPath,
  slackInstallUrlPath,
  slackLinkPath,
  testChannel,
  unlinkSlack,
  transitionPath,
  transitionsPath,
  updateChannel,
  updateTransition,
  updateWebhook,
  webhookDeliveriesPath,
  webhookPath,
  webhookPingPath,
  webhookRedeliverPath,
  webhookRotatePath,
  webhooksPath,
  type WebhookScope,
} from './integrations';
import type {
  GithubInstallationRead,
  GithubIssueLinkRead,
  GithubRepositoryRead,
  SlackChannelRead,
  SlackConnectionRead,
  SlackLinkRead,
  DiscordLinkRead,
  TransitionRead,
  WebhookDeliveryRead,
  WebhookEndpointRead,
} from '../types/Api';
import { withoutParse } from '../test/clientOptions';

const get = vi.fn<(path: string, options?: unknown) => Promise<unknown>>();
const post =
  vi.fn<
    (path: string, body?: unknown, options?: unknown) => Promise<unknown>
  >();
const patch =
  vi.fn<
    (path: string, body?: unknown, options?: unknown) => Promise<unknown>
  >();
const put =
  vi.fn<
    (path: string, body?: unknown, options?: unknown) => Promise<unknown>
  >();
const del = vi.fn<(path: string, options?: unknown) => Promise<unknown>>();

/**
 * A status carrying failure, standing in for the shared client's `ApiError`
 * without importing the real one, since the module under test sees the mock.
 */
class FakeApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string | null = null
  ) {
    super(`status ${status}`);
  }
}

vi.mock('../lib/errors', async () => {
  const actual =
    await vi.importActual<typeof import('../lib/errors')>('../lib/errors');
  return {
    ...actual,
    errorCode: (error: unknown) =>
      error instanceof FakeApiError ? error.code : null,
  };
});

vi.mock('./client', () => ({
  default: {
    get: (path: string, options?: unknown) => get(path, withoutParse(options)),
    post: (path: string, body?: unknown, options?: unknown) =>
      post(path, body, withoutParse(options)),
    patch: (path: string, body?: unknown, options?: unknown) =>
      patch(path, body, withoutParse(options)),
    put: (path: string, body?: unknown, options?: unknown) =>
      put(path, body, withoutParse(options)),
    delete: (path: string, options?: unknown) =>
      del(path, withoutParse(options)),
  },
  apiHostClient: {
    get: (path: string, options?: unknown) => get(path, withoutParse(options)),
  },
  isApiErrorWithStatus: (error: unknown) => error instanceof FakeApiError,
}));

const WS = 'ws-mine';
const TEAM = 'proj-1';
const WORKSPACE_SCOPE: WebhookScope = { workspaceId: WS, teamId: null };
const TEAM_SCOPE: WebhookScope = { workspaceId: WS, teamId: TEAM };

/** One installation in exactly the shape the backend serialises. */
const installation: GithubInstallationRead = {
  installation_id: '44551122',
  account_login: 'WebbPulse',
  account_type: 'Organization',
  repository_selection: 'selected',
  html_url:
    'https://github.com/organizations/WebbPulse/settings/installations/44551122',
  installed_by: 'user-1',
  installed_at: '2026-09-18T00:00:00Z',
  repository_count: 2,
  manage_url:
    'https://github.com/organizations/WebbPulse/settings/installations/44551122',
  avatar_url: 'https://avatars.githubusercontent.com/u/1',
  suspended: false,
  label_set: { enabled: false, include_public: false, queued: false },
};

/** One repository in exactly the shape the backend serialises. */
const repository: GithubRepositoryRead = {
  repository_id: '9001',
  full_name: 'WebbPulse/standupless',
  name: 'standupless',
  private: false,
  default_branch: 'main',
  team_id: null,
  linked_at: '2026-09-18T00:00:00Z',
};

/** One pull request link in exactly the shape the backend serialises. */
const link: GithubIssueLinkRead = {
  link_id: 'PR_node#iss-1',
  issue_id: 'iss-1',
  issue_key: 'ENG-1',
  repository_full_name: 'WebbPulse/standupless',
  pr_number: 7,
  pr_title: 'Boot the engine',
  pr_url: 'https://github.com/WebbPulse/standupless/pull/7',
  pr_state: 'open',
  author_login: 'someone',
  closes_issue: true,
  applied_status_id: 'st-2',
  linked_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
};

/** One webhook in exactly the shape a read returns, without a secret. */
const endpoint: WebhookEndpointRead = {
  webhook_id: 'wh-1',
  url: 'https://example.test/hook',
  label: 'Receiver',
  team_id: null,
  resource_types: ['issues'],
  enabled: true,
  secret_hint: 'ab12',
  created_by: 'user-1',
  created_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
  last_status: null,
  last_delivery_at: null,
  consecutive_failures: 0,
  disabled_reason: null,
  disabled_at: null,
};

/** One delivery in exactly the shape the log returns. */
const delivery: WebhookDeliveryRead = {
  delivery_id: 'dl-1',
  webhook_id: 'wh-1',
  event_type: 'Webhook',
  action: 'ping',
  state: 'delivered',
  is_test: true,
  redelivery_of: null,
  created_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
  next_attempt_at: null,
  attempts: [],
  request_body: '{}',
  request_truncated: false,
};

/** One transition rule in exactly the shape the backend serialises. */
const transition: TransitionRead = {
  transition_id: 'tr-1',
  team_id: TEAM,
  trigger: 'pr_merged',
  status_id: 'st-3',
  is_default: false,
};

beforeEach(() => {
  get.mockReset();
  post.mockReset();
  patch.mockReset();
  put.mockReset();
  del.mockReset();
});

describe('route paths', () => {
  it('builds every integrations path under the workspace prefix', () => {
    expect(installUrlPath(WS)).toBe('/workspaces/ws-mine/github/install-url');
    expect(installationPath(WS)).toBe(
      '/workspaces/ws-mine/github/installation'
    );
    expect(repositoriesPath(WS)).toBe(
      '/workspaces/ws-mine/github/repositories'
    );
    expect(repositoryPath(WS, '9001')).toBe(
      '/workspaces/ws-mine/github/repositories/9001'
    );
    expect(issueLinksPath(WS, 'iss-1')).toBe(
      '/workspaces/ws-mine/issues/iss-1/github-links'
    );
    expect(transitionsPath(WS, TEAM)).toBe(
      '/workspaces/ws-mine/teams/proj-1/github-transitions'
    );
    expect(transitionPath(WS, TEAM, 'tr-1')).toBe(
      '/workspaces/ws-mine/teams/proj-1/github-transitions/tr-1'
    );
  });

  it('builds every webhook path in the workspace scope', () => {
    expect(webhooksPath(WORKSPACE_SCOPE)).toBe('/workspaces/ws-mine/webhooks');
    expect(webhookPath(WORKSPACE_SCOPE, 'wh-1')).toBe(
      '/workspaces/ws-mine/webhooks/wh-1'
    );
    expect(webhookRotatePath(WORKSPACE_SCOPE, 'wh-1')).toBe(
      '/workspaces/ws-mine/webhooks/wh-1/rotate'
    );
    expect(webhookDeliveriesPath(WORKSPACE_SCOPE, 'wh-1')).toBe(
      '/workspaces/ws-mine/webhooks/wh-1/deliveries'
    );
    expect(webhookPingPath(WORKSPACE_SCOPE, 'wh-1')).toBe(
      '/workspaces/ws-mine/webhooks/wh-1/ping'
    );
    expect(webhookRedeliverPath(WORKSPACE_SCOPE, 'wh-1', 'dl-1')).toBe(
      '/workspaces/ws-mine/webhooks/wh-1/deliveries/dl-1/redeliver'
    );
  });

  it('builds every webhook path in the team scope', () => {
    expect(webhooksPath(TEAM_SCOPE)).toBe(
      '/workspaces/ws-mine/teams/proj-1/webhooks'
    );
    expect(webhookPath(TEAM_SCOPE, 'wh-1')).toBe(
      '/workspaces/ws-mine/teams/proj-1/webhooks/wh-1'
    );
    expect(webhookRotatePath(TEAM_SCOPE, 'wh-1')).toBe(
      '/workspaces/ws-mine/teams/proj-1/webhooks/wh-1/rotate'
    );
    expect(webhookDeliveriesPath(TEAM_SCOPE, 'wh-1')).toBe(
      '/workspaces/ws-mine/teams/proj-1/webhooks/wh-1/deliveries'
    );
    expect(webhookPingPath(TEAM_SCOPE, 'wh-1')).toBe(
      '/workspaces/ws-mine/teams/proj-1/webhooks/wh-1/ping'
    );
    expect(webhookRedeliverPath(TEAM_SCOPE, 'wh-1', 'dl-1')).toBe(
      '/workspaces/ws-mine/teams/proj-1/webhooks/wh-1/deliveries/dl-1/redeliver'
    );
  });
});

describe('the Slack App', () => {
  it('builds the Slack paths under the workspace prefix', () => {
    expect(slackConnectionPath(WS)).toBe('/workspaces/ws-mine/slack');
    expect(slackInstallUrlPath(WS)).toBe(
      '/workspaces/ws-mine/slack/install-url'
    );
    expect(slackChannelsPath(WS, TEAM)).toBe(
      '/workspaces/ws-mine/teams/proj-1/webhooks/slack-channels'
    );
  });

  it('reads the connection', async () => {
    const connection: SlackConnectionRead = {
      configured: true,
      installed: true,
      slack_team_id: 'T0123',
      slack_team_name: 'Acme',
      installed_by: 'user-1',
      installed_at: '2026-10-09T00:00:00Z',
    };
    get.mockResolvedValue({ data: connection });
    await expect(getSlackConnection(WS)).resolves.toEqual(connection);
    expect(get).toHaveBeenCalledWith(slackConnectionPath(WS), undefined);
  });

  it('asks for the install link with the team to return to', async () => {
    get.mockResolvedValue({
      data: {
        url: 'https://slack.com/oauth/v2/authorize?state=s',
        expires_at: 'z',
      },
    });
    const result = await getSlackInstallUrl(WS, TEAM);
    expect(get).toHaveBeenCalledWith(slackInstallUrlPath(WS), {
      query: { team_id: TEAM },
    });
    expect(result.url).toContain('state=');
  });

  it('asks for the install link without a team when there is none', async () => {
    get.mockResolvedValue({
      data: { url: 'https://slack.com/x', expires_at: 'z' },
    });
    await getSlackInstallUrl(WS);
    expect(get).toHaveBeenCalledWith(slackInstallUrlPath(WS), undefined);
  });

  it('removes the App from the workspace', async () => {
    del.mockResolvedValue({ data: null });
    await deleteSlackConnection(WS);
    expect(del).toHaveBeenCalledWith(slackConnectionPath(WS), undefined);
  });

  it('lists the channels the bot can post to and tolerates a body that is not an array', async () => {
    const channels: SlackChannelRead[] = [
      { id: 'C0123', name: 'eng', is_private: false },
    ];
    get.mockResolvedValueOnce({ data: channels });
    await expect(listSlackChannels(WS, TEAM)).resolves.toEqual(channels);
    expect(get).toHaveBeenCalledWith(slackChannelsPath(WS, TEAM), undefined);
    get.mockResolvedValueOnce({ data: null });
    await expect(listSlackChannels(WS, TEAM)).resolves.toEqual([]);
  });

  it("reads, makes and removes the caller's own direct message link", async () => {
    expect(slackLinkPath(WS)).toBe('/workspaces/ws-mine/slack/me');
    const link: SlackLinkRead = {
      configured: true,
      available: true,
      linked: true,
      slack_user_id: 'U0123',
      slack_team_name: 'Acme',
      linked_at: '2026-10-23T00:00:00Z',
      problem: null,
    };
    get.mockResolvedValue({ data: link });
    await expect(getSlackLink(WS)).resolves.toEqual(link);
    expect(get).toHaveBeenCalledWith(slackLinkPath(WS), undefined);
    put.mockResolvedValue({ data: link });
    await expect(linkSlack(WS)).resolves.toEqual(link);
    expect(put).toHaveBeenCalledWith(slackLinkPath(WS), {}, undefined);
    del.mockResolvedValue({ data: null });
    await unlinkSlack(WS);
    expect(del).toHaveBeenCalledWith(slackLinkPath(WS), undefined);
  });

  it("reads, starts and removes the caller's own Discord link", async () => {
    expect(discordLinkPath(WS)).toBe('/workspaces/ws-mine/discord/me');
    expect(discordLinkUrlPath(WS)).toBe(
      '/workspaces/ws-mine/discord/me/link-url'
    );
    const link: DiscordLinkRead = {
      configured: true,
      available: true,
      linked: true,
      discord_user_id: '1100000000000000002',
      guild_name: 'Acme',
      linked_at: '2026-10-24T00:00:00Z',
      problem: null,
    };
    get.mockResolvedValueOnce({ data: link });
    await expect(getDiscordLink(WS)).resolves.toEqual(link);
    expect(get).toHaveBeenCalledWith(discordLinkPath(WS), undefined);
    const started = {
      url: 'https://discord.com/oauth2/authorize?scope=identify',
      expires_at: '2026-10-24T00:10:00Z',
    };
    get.mockResolvedValueOnce({ data: started });
    await expect(getDiscordLinkUrl(WS)).resolves.toEqual(started);
    expect(get).toHaveBeenCalledWith(discordLinkUrlPath(WS), undefined);
    del.mockResolvedValue({ data: null });
    await unlinkDiscord(WS);
    expect(del).toHaveBeenCalledWith(discordLinkPath(WS), undefined);
  });
});

describe('the workspace channels', () => {
  it('builds the workspace channel paths without a team segment', () => {
    expect(channelsPath(WS, null)).toBe(
      '/workspaces/ws-mine/webhooks/channels'
    );
    expect(channelsPath(WS, TEAM)).toBe(
      '/workspaces/ws-mine/teams/proj-1/webhooks/channels'
    );
    expect(channelPath(WS, null, 'ch-1')).toBe(
      '/workspaces/ws-mine/webhooks/channels/ch-1'
    );
    expect(channelTestPath(WS, null, 'ch-1')).toBe(
      '/workspaces/ws-mine/webhooks/channels/ch-1/test'
    );
    expect(slackChannelsPath(WS, null)).toBe(
      '/workspaces/ws-mine/slack/channels'
    );
    expect(discordChannelsPath(WS, null)).toBe(
      '/workspaces/ws-mine/discord/channels'
    );
  });

  it('lists, adds, edits, tests and removes a workspace channel', async () => {
    get.mockResolvedValue({ data: [] });
    await expect(listChannels(WS, null)).resolves.toEqual([]);
    expect(get).toHaveBeenCalledWith(channelsPath(WS, null), undefined);

    post.mockResolvedValue({ data: { channel_id: 'ch-1' } });
    await createChannel(WS, null, {
      slack_channel_id: 'C0123',
      events: ['issue_created'],
      team_ids: [TEAM],
    });
    expect(post).toHaveBeenCalledWith(
      channelsPath(WS, null),
      {
        slack_channel_id: 'C0123',
        events: ['issue_created'],
        team_ids: [TEAM],
      },
      undefined
    );

    patch.mockResolvedValue({ data: { channel_id: 'ch-1' } });
    await updateChannel(WS, null, 'ch-1', { team_ids: [] });
    expect(patch).toHaveBeenCalledWith(
      channelPath(WS, null, 'ch-1'),
      { team_ids: [] },
      undefined
    );

    post.mockResolvedValue({
      data: { delivered: true, status_code: 200, error: null },
    });
    await testChannel(WS, null, 'ch-1');
    expect(post).toHaveBeenCalledWith(
      channelTestPath(WS, null, 'ch-1'),
      {},
      undefined
    );

    del.mockResolvedValue({ data: null });
    await deleteChannel(WS, null, 'ch-1');
    expect(del).toHaveBeenCalledWith(channelPath(WS, null, 'ch-1'), undefined);
  });
});

describe('the install flow', () => {
  it('fetches the install url when it is asked for', async () => {
    get.mockResolvedValue({
      data: {
        url: 'https://github.com/apps/x/installations/new?state=s',
        expires_at: 'z',
      },
    });
    const result = await getInstallUrl(WS);
    expect(get).toHaveBeenCalledWith(installUrlPath(WS), undefined);
    expect(result.url).toContain('state=');
  });

  it('reads the installation when there is one', async () => {
    get.mockResolvedValue({ data: installation });
    await expect(getInstallation(WS)).resolves.toEqual(installation);
  });

  it('reads a missing installation as null rather than failing', async () => {
    get.mockRejectedValue(new FakeApiError(404));
    await expect(getInstallation(WS)).resolves.toBeNull();
  });

  it('settles a missing installation rather than leaving it a failure', async () => {
    get.mockRejectedValue(new FakeApiError(404));
    await expect(readInstallation(WS)).resolves.toEqual({
      status: 'not_installed',
    });
  });

  it.each([409, 503])(
    'tells an unconfigured environment apart from a missing installation on a %i',
    async (status) => {
      get.mockRejectedValue(new FakeApiError(status, 'NOT_CONFIGURED'));
      await expect(readInstallation(WS)).resolves.toEqual({
        status: 'not_configured',
      });
    }
  );

  it.each([409, 503])(
    'still throws a %i that is not the app being unconfigured',
    async (status) => {
      get.mockRejectedValue(new FakeApiError(status));
      await expect(readInstallation(WS)).rejects.toBeInstanceOf(FakeApiError);
    }
  );

  it('reports an installation it did read', async () => {
    get.mockResolvedValue({ data: installation });
    await expect(readInstallation(WS)).resolves.toEqual({
      status: 'installed',
      installation,
    });
  });

  it('still throws when the caller may not look at the workspace', async () => {
    get.mockRejectedValue(new FakeApiError(403));
    await expect(getInstallation(WS)).rejects.toBeInstanceOf(FakeApiError);
  });

  it('rethrows a failure the client did not recognise', async () => {
    get.mockRejectedValue(new Error('network down'));
    await expect(getInstallation(WS)).rejects.toThrow('network down');
  });

  it('forgets the installation on this side', async () => {
    del.mockResolvedValue({ data: null });
    await deleteInstallation(WS);
    expect(del).toHaveBeenCalledWith(installationPath(WS), undefined);
  });

  it('puts the workspace label set under the installation', async () => {
    const answer = { enabled: true, include_public: false, queued: true };
    put.mockResolvedValue({ data: answer });
    await expect(
      setLabelSet(WS, { enabled: true, include_public: false })
    ).resolves.toEqual(answer);
    expect(put).toHaveBeenCalledWith(
      `${installationPath(WS)}/label-set`,
      { enabled: true, include_public: false },
      undefined
    );
  });
});

describe('repositories', () => {
  it('lists them and tolerates a body that is not an array', async () => {
    get.mockResolvedValue({ data: [repository] });
    await expect(listRepositories(WS)).resolves.toEqual([repository]);
    get.mockResolvedValue({ data: null });
    await expect(listRepositories(WS)).resolves.toEqual([]);
  });

  it('sends an explicit null to unpin a repository', async () => {
    patch.mockResolvedValue({ data: repository });
    await linkRepository(WS, '9001', null);
    expect(patch).toHaveBeenCalledWith(
      repositoryPath(WS, '9001'),
      { team_id: null },
      undefined
    );
  });

  it('sends the team id to pin a repository', async () => {
    patch.mockResolvedValue({ data: { ...repository, team_id: TEAM } });
    await linkRepository(WS, '9001', TEAM);
    expect(patch).toHaveBeenCalledWith(
      repositoryPath(WS, '9001'),
      { team_id: TEAM },
      undefined
    );
  });
});

describe('issue links', () => {
  it('returns the page and its cursor', async () => {
    get.mockResolvedValue({ data: { items: [link], next_cursor: 'c2' } });
    const page = await listIssueLinks(WS, 'iss-1', { limit: 10 });
    expect(get).toHaveBeenCalledWith(issueLinksPath(WS, 'iss-1'), {
      query: { limit: 10 },
    });
    expect(page.items).toEqual([link]);
    expect(page.next_cursor).toBe('c2');
  });

  it('reads an empty page when the body carries no items', async () => {
    get.mockResolvedValue({ data: {} });
    const page = await listIssueLinks(WS, 'iss-1');
    expect(page.items).toEqual([]);
    expect(page.next_cursor).toBeNull();
  });
});

describe('transition rules', () => {
  it('lists, creates, updates and deletes a rule', async () => {
    get.mockResolvedValue({ data: [transition] });
    await expect(listTransitions(WS, TEAM)).resolves.toEqual([transition]);

    post.mockResolvedValue({ data: transition });
    await createTransition(WS, TEAM, {
      trigger: 'pr_merged',
      status_id: 'st-3',
    });
    expect(post).toHaveBeenCalledWith(
      transitionsPath(WS, TEAM),
      { trigger: 'pr_merged', status_id: 'st-3' },
      undefined
    );

    patch.mockResolvedValue({ data: transition });
    await updateTransition(WS, TEAM, 'tr-1', { status_id: null });
    expect(patch).toHaveBeenCalledWith(
      transitionPath(WS, TEAM, 'tr-1'),
      { status_id: null },
      undefined
    );

    put.mockResolvedValue({ data: [transition] });
    const rules = [
      { trigger: 'pr_merged', branch_pattern: 'main', status_id: 'st-3' },
    ];
    await expect(replaceTransitions(WS, TEAM, { rules })).resolves.toEqual([
      transition,
    ]);
    expect(put).toHaveBeenCalledWith(
      transitionsPath(WS, TEAM),
      { rules },
      undefined
    );

    del.mockResolvedValue({ data: null });
    await deleteTransition(WS, TEAM, 'tr-1');
    expect(del).toHaveBeenCalledWith(
      transitionPath(WS, TEAM, 'tr-1'),
      undefined
    );
  });
});

describe('webhooks', () => {
  it('lists webhooks without a secret', async () => {
    get.mockResolvedValue({ data: [endpoint] });
    const rows = await listWebhooks(TEAM_SCOPE);
    expect(get).toHaveBeenCalledWith(webhooksPath(TEAM_SCOPE), undefined);
    expect(rows[0]?.secret).toBeUndefined();
  });

  it('returns the secret the create call mints', async () => {
    post.mockResolvedValue({ data: { ...endpoint, secret: 'whsec_abc' } });
    const created = await createWebhook(WORKSPACE_SCOPE, {
      url: 'https://example.test/hook',
      label: 'Receiver',
      resource_types: ['issues', 'comments'],
      team_id: TEAM,
    });
    expect(post).toHaveBeenCalledWith(
      webhooksPath(WORKSPACE_SCOPE),
      {
        url: 'https://example.test/hook',
        label: 'Receiver',
        resource_types: ['issues', 'comments'],
        team_id: TEAM,
      },
      undefined
    );
    expect(created.secret).toBe('whsec_abc');
  });

  it('returns the secret a rotate mints', async () => {
    post.mockResolvedValue({ data: { ...endpoint, secret: 'whsec_next' } });
    const rotated = await rotateWebhookSecret(WORKSPACE_SCOPE, 'wh-1');
    expect(post).toHaveBeenCalledWith(
      webhookRotatePath(WORKSPACE_SCOPE, 'wh-1'),
      {},
      undefined
    );
    expect(rotated.secret).toBe('whsec_next');
  });

  it('updates and deletes a webhook', async () => {
    patch.mockResolvedValue({ data: { ...endpoint, enabled: false } });
    await updateWebhook(TEAM_SCOPE, 'wh-1', { enabled: false });
    expect(patch).toHaveBeenCalledWith(
      webhookPath(TEAM_SCOPE, 'wh-1'),
      { enabled: false },
      undefined
    );

    del.mockResolvedValue({ data: null });
    await deleteWebhook(TEAM_SCOPE, 'wh-1');
    expect(del).toHaveBeenCalledWith(
      webhookPath(TEAM_SCOPE, 'wh-1'),
      undefined
    );
  });

  it('reads the delivery log', async () => {
    get.mockResolvedValue({ data: [delivery] });
    const rows = await listWebhookDeliveries(WORKSPACE_SCOPE, 'wh-1');
    expect(get).toHaveBeenCalledWith(
      webhookDeliveriesPath(WORKSPACE_SCOPE, 'wh-1'),
      undefined
    );
    expect(rows).toEqual([delivery]);
  });

  it('reads a missing log as empty', async () => {
    get.mockResolvedValue({ data: null });
    expect(await listWebhookDeliveries(WORKSPACE_SCOPE, 'wh-1')).toEqual([]);
  });

  it('sends a test ping and returns its delivery', async () => {
    post.mockResolvedValue({ data: delivery });
    const sent = await pingWebhook(TEAM_SCOPE, 'wh-1');
    expect(post).toHaveBeenCalledWith(
      webhookPingPath(TEAM_SCOPE, 'wh-1'),
      {},
      undefined
    );
    expect(sent.is_test).toBe(true);
  });

  it('redelivers one delivery', async () => {
    post.mockResolvedValue({
      data: { ...delivery, delivery_id: 'dl-2', redelivery_of: 'dl-1' },
    });
    const again = await redeliverWebhookDelivery(
      WORKSPACE_SCOPE,
      'wh-1',
      'dl-1'
    );
    expect(post).toHaveBeenCalledWith(
      webhookRedeliverPath(WORKSPACE_SCOPE, 'wh-1', 'dl-1'),
      {},
      undefined
    );
    expect(again.redelivery_of).toBe('dl-1');
  });
});

describe('GitLab connections', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('lists the workspace connections', async () => {
    get.mockResolvedValue({ data: { configured: true, connections: [] } });
    await expect(listGitlabConnections(WS)).resolves.toEqual({
      configured: true,
      connections: [],
    });
    expect(get).toHaveBeenCalledWith(gitlabConnectionsPath(WS), undefined);
    expect(gitlabConnectionsPath(WS)).toBe(
      `/workspaces/${WS}/gitlab/connections`
    );
  });

  it('connects a group with its token and reads the secret back', async () => {
    post.mockResolvedValue({
      data: { connection_id: 'gl', webhook_secret: 's' },
    });
    const body = {
      instance_url: '',
      scope_kind: 'group' as const,
      scope_path: 'acme',
      access_token: 'glpat-x',
    };
    const created = await createGitlabConnection(WS, body);
    expect(post).toHaveBeenCalledWith(
      gitlabConnectionsPath(WS),
      body,
      undefined
    );
    expect(created.webhook_secret).toBe('s');
  });

  it('rotates and removes one connection', async () => {
    post.mockResolvedValue({
      data: { connection_id: 'gl', webhook_secret: 't' },
    });
    await rotateGitlabSecret(WS, 'gl');
    expect(post).toHaveBeenCalledWith(
      gitlabRotatePath(WS, 'gl'),
      {},
      undefined
    );
    expect(gitlabRotatePath(WS, 'gl')).toBe(
      `/workspaces/${WS}/gitlab/connections/gl/rotate-secret`
    );
    del.mockResolvedValue({ data: null });
    await deleteGitlabConnection(WS, 'gl');
    expect(del).toHaveBeenCalledWith(gitlabConnectionPath(WS, 'gl'), undefined);
  });
});
