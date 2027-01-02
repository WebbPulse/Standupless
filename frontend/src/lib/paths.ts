/**
 * Every in-application route, built in one place so a path is spelled once.
 *
 * The nouns here are the product's nouns and the API's nouns, which are the
 * same nouns: a team owns the key prefix, the statuses, the labels, the
 * members and the cycles, and a project is a dated body of work that rolls up
 * its issues. Nothing translates between the two layers.
 */

import { readableId } from './readableIds';

/**
 * The workspace picker. With a single workspace it forwards straight into
 * that workspace, which is where signing in and the home page send people.
 */
export const WORKSPACES_PATH = '/workspaces';

/**
 * The workspace picker held open even for someone with one workspace, for the
 * places that ask to see the list on purpose.
 */
export const ALL_WORKSPACES_PATH = '/workspaces?all=1';

/**
 * The query parameter that holds the home page open for a signed in visitor,
 * who is otherwise sent on into their workspace.
 */
export const LANDING_PARAM = 'landing';

/** Whether a path is a page inside a workspace, whichever workspace it names. */
export const isWorkspacePath = (pathname: string): boolean =>
  /^\/w\/[^/]/.test(pathname);

/** The page that creates a workspace. */
export const NEW_WORKSPACE_PATH = '/workspaces/new';

/** The privacy policy, public to everyone. */
export const PRIVACY_PATH = '/privacy';

/** The terms of service, public to everyone. */
export const TERMS_PATH = '/terms';

/** The plans and their prices, public to everyone. */
export const PRICING_PATH = '/pricing';

/** The cancellation and refund policy, public to everyone. */
export const REFUNDS_PATH = '/refunds';

/** How to reach the person who runs Standupless, public to everyone. */
export const CONTACT_PATH = '/contact';

/**
 * The page the desktop app opens in the system browser to hand a sign-in back
 * to itself. It needs a signed in browser and mints nothing until asked.
 */
export const DESKTOP_HANDOFF_PATH = '/desktop-handoff';

/**
 * The query parameter the desktop app adds to the sign-in page when a browser
 * handoff could not be completed, naming why.
 */
export const DESKTOP_HANDOFF_FAILED_PARAM = 'desktop_handoff';

/** The desktop and mobile downloads, public to everyone. */
export const DOWNLOAD_PATH = '/download';

/** The signed out page a person lands on after deleting their account. */
export const ACCOUNT_DELETED_PATH = '/account-deleted';

/** The base path of one workspace's pages. */
export const workspacePath = (slug: string): string => `/w/${slug}`;

/** A team's issue list, which is the team's home. */
export const teamPath = (slug: string, keyPrefix: string): string =>
  `${workspacePath(slug)}/team/${keyPrefix}`;

/** A team's archive: its archived issues and nothing else. */
export const teamArchivePath = (slug: string, keyPrefix: string): string =>
  `${teamPath(slug, keyPrefix)}/archive`;

/** A team's recently deleted issues, restorable until the trash purges them. */
export const teamTrashPath = (slug: string, keyPrefix: string): string =>
  `${teamPath(slug, keyPrefix)}/trash`;

/** A team's triage inbox: issues filed from outside the team, waiting to be worked. */
export const teamTriagePath = (slug: string, keyPrefix: string): string =>
  `${teamPath(slug, keyPrefix)}/triage`;

/** A team's board. */
export const teamBoardPath = (slug: string, keyPrefix: string): string =>
  `${teamPath(slug, keyPrefix)}/board`;

/** A team's cycles. */
export const teamCyclesPath = (slug: string, keyPrefix: string): string =>
  `${teamPath(slug, keyPrefix)}/cycles`;

/** A team's running cycle, which redirects to that cycle or to the cycles list. */
export const teamCurrentCyclePath = (slug: string, keyPrefix: string): string =>
  `${teamCyclesPath(slug, keyPrefix)}/current`;

/** A team's standup digest, for the date in `?date=` or the next one. */
export const teamStandupPath = (slug: string, keyPrefix: string): string =>
  `${teamPath(slug, keyPrefix)}/standup`;

/** A team's documents: the pages filed under the team rather than a project. */
export const teamDocumentsPagePath = (
  slug: string,
  keyPrefix: string
): string => `${teamPath(slug, keyPrefix)}/documents`;

/** A team's settings: statuses, labels, members, transitions and repositories. */
export const teamSettingsPath = (slug: string, keyPrefix: string): string =>
  `${teamPath(slug, keyPrefix)}/settings`;

/** One section of a team's settings, which the page scrolls to on load. */
export const teamSettingsSectionPath = (
  slug: string,
  keyPrefix: string,
  section: string
): string => `${teamSettingsPath(slug, keyPrefix)}#team-settings-${section}`;

/** Every project across the teams the caller can see. */
export const projectsPath = (slug: string): string =>
  `${workspacePath(slug)}/projects`;

/** A project as a path is built from: its id alone, or its id and name. */
export type ProjectRef =
  string | { project_id: string; name?: string | null | undefined };

/** An initiative as a path is built from: its id alone, or its id and name. */
export type InitiativeRef =
  string | { initiative_id: string; name?: string | null | undefined };

/** The path segment a project is addressed by, readable when its name is known. */
const projectSegment = (project: ProjectRef): string =>
  typeof project === 'string'
    ? project
    : readableId(project.project_id, project.name);

/** The path segment an initiative is addressed by, readable when its name is known. */
const initiativeSegment = (initiative: InitiativeRef): string =>
  typeof initiative === 'string'
    ? initiative
    : readableId(initiative.initiative_id, initiative.name);

/**
 * One project, as `<name-slug>-<id>` when the name is known. Projects are
 * workspace level, so the id alone opens one and a page reached by a bare id
 * rewrites itself to the readable form; a team's key prefix may still ride
 * along in the query to keep the sidebar on the team the reader came from.
 */
export const projectPath = (
  slug: string,
  project: ProjectRef,
  teamKeyPrefix?: string
): string =>
  `${projectsPath(slug)}/${projectSegment(project)}${
    teamKeyPrefix === undefined || teamKeyPrefix === ''
      ? ''
      : `?team=${encodeURIComponent(teamKeyPrefix)}`
  }`;

/** One project opened on its issues tab, filtered to one of its milestones. */
export const projectMilestonePath = (
  slug: string,
  project: ProjectRef,
  milestoneId: string
): string =>
  `${projectsPath(slug)}/${projectSegment(project)}?${new URLSearchParams([
    ['tab', 'issues'],
    ['f', `milestone.is:${milestoneId}`],
  ]).toString()}`;

/** One document, reached by its own id whichever project or initiative holds it. */
export const documentPath = (slug: string, documentId: string): string =>
  `${workspacePath(slug)}/documents/${documentId}`;

/** One project opened on its Updates tab, where a notification about one lands. */
export const projectUpdatesTabPath = (
  slug: string,
  project: ProjectRef
): string => `${projectPath(slug, project)}?tab=updates`;

/** Every initiative in the workspace. */
export const initiativesPath = (slug: string): string =>
  `${workspacePath(slug)}/initiatives`;

/**
 * One initiative, as `<name-slug>-<id>` when the name is known. It is
 * workspace level, so the id alone opens it.
 */
export const initiativePath = (
  slug: string,
  initiative: InitiativeRef
): string => `${initiativesPath(slug)}/${initiativeSegment(initiative)}`;

/** Every customer of the workspace. */
export const customersPath = (slug: string): string =>
  `${workspacePath(slug)}/customers`;

/** One customer, reached by its id. */
export const customerPath = (slug: string, customerId: string): string =>
  `${customersPath(slug)}/${customerId}`;

/** One cycle of a team. */
export const cyclePath = (
  slug: string,
  keyPrefix: string,
  cycleId: string
): string =>
  `${teamCyclesPath(slug, keyPrefix)}/${encodeURIComponent(cycleId)}`;

/** A team's releases, newest first. */
export const teamReleasesPath = (slug: string, keyPrefix: string): string =>
  `${teamPath(slug, keyPrefix)}/releases`;

/** One release of a team. */
export const releasePath = (
  slug: string,
  keyPrefix: string,
  releaseId: string
): string =>
  `${teamReleasesPath(slug, keyPrefix)}/${encodeURIComponent(releaseId)}`;

/** The workspace roadmap. */
export const roadmapPath = (slug: string): string =>
  `${workspacePath(slug)}/roadmap`;

/** The caller's own issues across every team. */
export const myIssuesPath = (slug: string): string =>
  `${workspacePath(slug)}/issues`;

/** One member's page, optionally opened on a tab other than Assigned. */
export const memberPath = (
  slug: string,
  userId: string,
  tab?: string
): string =>
  `${workspacePath(slug)}/members/${userId}${
    tab === undefined || tab === 'assigned' ? '' : `?tab=${tab}`
  }`;

/** One issue, addressed by the key a person can type from memory. */
export const issuePath = (slug: string, issueKey: string): string =>
  `${workspacePath(slug)}/issues/${issueKey}`;

/** The workspace inbox. */
export const inboxPath = (slug: string): string =>
  `${workspacePath(slug)}/inbox`;

/** The pull requests waiting on the caller as a reviewer. */
export const reviewsPath = (slug: string): string =>
  `${workspacePath(slug)}/reviews`;

/** The caller's Pulse of project and initiative updates. */
export const pulsePath = (slug: string): string =>
  `${workspacePath(slug)}/pulse`;

/** Workspace search. */
export const searchPath = (slug: string): string =>
  `${workspacePath(slug)}/search`;

/** The saved views page. */
export const viewsPath = (slug: string): string =>
  `${workspacePath(slug)}/views`;

/** The page that composes a new view over every team. */
export const newViewPath = (slug: string): string => `${viewsPath(slug)}/new`;

/** The dashboards tab of the saved views page. */
export const dashboardsPath = (slug: string): string =>
  `${viewsPath(slug)}?tab=dashboards`;

/** The dashboards tab of one team's views page. */
export const teamDashboardsPath = (slug: string, keyPrefix: string): string =>
  `${teamPath(slug, keyPrefix)}/views?tab=dashboards`;

/** One dashboard. */
export const dashboardPath = (slug: string, dashboardId: string): string =>
  `${viewsPath(slug)}/dashboards/${encodeURIComponent(dashboardId)}`;

/** Workspace settings. */
export const settingsPath = (slug: string): string =>
  `${workspacePath(slug)}/settings`;

/** One saved view, run as an issue list. */
export const viewPath = (slug: string, viewId: string): string =>
  `${viewsPath(slug)}/${encodeURIComponent(viewId)}`;

/** The projects list filtered to one team. */
export const teamProjectsPath = (slug: string, keyPrefix: string): string =>
  `${projectsPath(slug)}?team=${encodeURIComponent(keyPrefix)}`;

/** The initiatives list filtered to the ones one team leads. */
export const teamInitiativesPath = (slug: string, keyPrefix: string): string =>
  `${initiativesPath(slug)}?team=${encodeURIComponent(keyPrefix)}`;

/** The saved views shared with one team. */
export const teamViewsPath = (slug: string, keyPrefix: string): string =>
  `${teamPath(slug, keyPrefix)}/views`;

/** The workspace settings page that lists every team. */
export const settingsTeamsPath = (slug: string): string =>
  `${settingsPath(slug)}/teams`;

/** The workspace Workflow settings page, where the inherited statuses are edited. */
export const workflowSettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/workflow`;

/** The workspace Labels settings page, where the inherited labels are edited. */
export const labelsSettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/labels`;

/** The workspace's share links, where every published link can be revoked. */
export const shareLinksSettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/share-links`;

/** The workspace integrations page, where Slack and Discord are connected and workspace channels are managed. */
export const integrationsSettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/integrations`;

/** The admin only workspace export page, where JSON bundles are made and downloaded. */
export const exportSettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/export`;

/** The admin only issue import page, where CSV files from other trackers are brought in. */
export const importSettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/import`;

/** The workspace issue templates every team inherits. */
export const templatesSettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/templates`;

/** The workspace plan, seats and invoices. */
export const billingSettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/billing`;

/** The admin only page that turns optional workspace areas on and off. */
export const featuresSettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/features`;

/** The admin only workspace security policy: SSO, two-factor and domains. */
export const workspaceSecuritySettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/security`;

/** The admin only audit log of workspace events. */
export const auditLogSettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/audit-log`;

/** The caller's own profile: their name, handle and avatar. */
export const profileSettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/account/profile`;

/** The caller's own interface preferences: home view, week start, names, text size and theme. */
export const preferencesSettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/account/preferences`;

/** The caller's own sign-in email, sessions, passkeys and account deletion. */
export const accountSecuritySettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/account/security`;

/** The caller's own notification preferences, timezone and digest. */
export const notificationSettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/notifications`;

/** The caller's own API keys, the settings page every role may open. */
export const apiKeysPath = (slug: string): string =>
  `${settingsPath(slug)}/api-keys`;

/** The connected apps settings page, where authorized OAuth clients are revoked. */
export const connectedAppsPath = (slug: string): string =>
  `${settingsPath(slug)}/connected-apps`;

/** The admin only settings page where a workspace's agents and their keys are managed. */
export const agentsSettingsPath = (slug: string): string =>
  `${settingsPath(slug)}/agents`;

/** The caller's private agent profiles, the settings page every role may open. */
export const agentProfilesPath = (slug: string): string =>
  `${settingsPath(slug)}/agent-profiles`;

/** The settings page with the MCP server address and the CLI install steps. */
export const mcpAndCliPath = (slug: string): string =>
  `${settingsPath(slug)}/mcp-and-cli`;

/** The MCP section of the MCP and CLI settings page. */
export const mcpSetupPath = (slug: string): string =>
  `${mcpAndCliPath(slug)}#mcp`;

/** The CLI section of the MCP and CLI settings page. */
export const cliSetupPath = (slug: string): string =>
  `${mcpAndCliPath(slug)}#cli`;

/**
 * The key prefix of the team the current route is inside, or null. A team page
 * names it in the path, an issue page in the issue key, and the projects and
 * initiatives lists in their `team` query. The shell reads this rather than
 * route params because it sits above the route that declares them.
 */
export const routeTeamPrefix = (
  pathname: string,
  search = ''
): string | null => {
  const team = /^\/w\/[^/]+\/team\/([^/]+)/.exec(pathname);
  if (team?.[1] !== undefined) return decodeURIComponent(team[1]);
  const issue = /^\/w\/[^/]+\/issues\/([A-Za-z][A-Za-z0-9]*)-\d+/.exec(
    pathname
  );
  if (issue?.[1] !== undefined) return issue[1].toUpperCase();
  if (/^\/w\/[^/]+\/(projects(\/|$)|initiatives\/?$)/.test(pathname)) {
    return new URLSearchParams(search).get('team');
  }
  return null;
};

/** The issue key the current route shows, or null off an issue page. */
export const routeIssueKey = (pathname: string): string | null => {
  const match = /^\/w\/[^/]+\/issues\/([A-Za-z][A-Za-z0-9]*-\d+)/.exec(
    pathname
  );
  return match?.[1] === undefined ? null : match[1].toUpperCase();
};

/** The merged OpenAPI document, published as a static file beside the app. */
export const OPENAPI_DOCUMENT_PATH = '/openapi.json';
