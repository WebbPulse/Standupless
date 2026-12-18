/**
 * Every page outside the issue views loads on demand: a deep link to each one
 * shows its loading state first and then the page, while the shell, the
 * public pages and the issue views draw in the first render with no loading
 * state. Guards and layouts are stood in for by plain outlets and every page
 * by a stub, so what is tested is the route table and how it loads, not the
 * pages themselves. The app is imported afresh for each case, so each lazy
 * page starts unloaded.
 */

import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { PAGE_LOADING_LABEL } from './components/routes/LazyRoute';

const { pageModule, outletModule } = vi.hoisted(() => ({
  /**
   * A stub page module that draws its name.
   *
   * @param name - The page's name.
   * @returns The module.
   */
  pageModule: async (name: string) => {
    const { createElement } = await import('react');
    return { default: () => createElement('p', null, `${name} page`) };
  },
  /**
   * A stub guard or layout module that renders its child route.
   *
   * @returns The module.
   */
  outletModule: async () => {
    const { Outlet } = await import('react-router-dom');
    return { default: Outlet };
  },
}));

vi.mock('./components/workspace/SettingsLayout', outletModule);
vi.mock('./components/workspace/WorkspaceLayout', outletModule);
vi.mock('./contexts/WorkspaceContext', outletModule);
vi.mock('./pages/authentication/ForgotPassword', () =>
  pageModule('ForgotPassword')
);
vi.mock('./pages/authentication/Login', () => pageModule('Login'));
vi.mock('./pages/authentication/Register', () => pageModule('Register'));
vi.mock('./pages/authentication/ResetPassword', () =>
  pageModule('ResetPassword')
);
vi.mock('./pages/board/Board', () => pageModule('Board'));
vi.mock('./components/workspace/FeatureGate', outletModule);
vi.mock('./pages/landing/Landing', () => pageModule('Landing'));
vi.mock('./pages/legal/Privacy', () => pageModule('Privacy'));
vi.mock('./pages/legal/Refunds', () => pageModule('Refunds'));
vi.mock('./pages/legal/Terms', () => pageModule('Terms'));
vi.mock('./pages/contact/Contact', () => pageModule('Contact'));
vi.mock('./pages/download/Download', () => pageModule('Download'));
vi.mock('./pages/pricing/Pricing', () => pageModule('Pricing'));
vi.mock('./pages/issues/IssueDetail', () => pageModule('IssueDetail'));
vi.mock('./pages/issues/MyIssues', () => pageModule('MyIssues'));
vi.mock('./pages/issues/NewIssue', () => pageModule('NewIssue'));
vi.mock('./pages/NotFound', () => pageModule('NotFound'));
vi.mock('./pages/teams/Team', () => pageModule('Team'));
vi.mock('./pages/workspaces/WorkspaceHome', () => pageModule('WorkspaceHome'));
vi.mock('./pages/workspaces/Workspaces', () => pageModule('Workspaces'));
vi.mock('./pages/invites/AcceptInvite', () => pageModule('AcceptInvite'));
vi.mock('./pages/invites/JoinWorkspace', () => pageModule('JoinWorkspace'));
vi.mock('./pages/authentication/Security', () => pageModule('Security'));
vi.mock('./pages/apps/AppAccess', () => pageModule('AppAccess'));
vi.mock('./pages/authentication/VerifyEmail', () => pageModule('VerifyEmail'));
vi.mock('./pages/authentication/VerifyEmailChange', () =>
  pageModule('VerifyEmailChange')
);
vi.mock('./pages/admin/GithubApp', () => pageModule('GithubApp'));
vi.mock('./pages/admin/GithubAppCreated', () => pageModule('GithubAppCreated'));
vi.mock('./pages/shared/SharedView', () => pageModule('SharedView'));
vi.mock('./pages/desktop/DesktopHandoff', () => pageModule('DesktopHandoff'));
vi.mock('./pages/authentication/AccountDeleted', () =>
  pageModule('AccountDeleted')
);
vi.mock('./pages/workspaces/CreateWorkspace', () =>
  pageModule('CreateWorkspace')
);
vi.mock('./pages/workspaces/WorkspaceSettings', () =>
  pageModule('WorkspaceSettings')
);
vi.mock('./pages/workspaces/TeamsSettings', () => pageModule('TeamsSettings'));
vi.mock('./pages/workspaces/WorkspaceWorkflowSettings', () =>
  pageModule('WorkspaceWorkflowSettings')
);
vi.mock('./pages/workspaces/WorkspaceLabelsSettings', () =>
  pageModule('WorkspaceLabelsSettings')
);
vi.mock('./pages/workspaces/ProjectLabelsSettings', () =>
  pageModule('ProjectLabelsSettings')
);
vi.mock('./pages/workspaces/CustomEmojiSettings', () =>
  pageModule('CustomEmojiSettings')
);
vi.mock('./pages/workspaces/ProjectStatusesSettings', () =>
  pageModule('ProjectStatusesSettings')
);
vi.mock('./pages/workspaces/CustomersSettings', () =>
  pageModule('CustomersSettings')
);
vi.mock('./pages/workspaces/WorkspaceTemplatesSettings', () =>
  pageModule('WorkspaceTemplatesSettings')
);
vi.mock('./pages/workspaces/BillingSettings', () =>
  pageModule('BillingSettings')
);
vi.mock('./pages/workspaces/ApiKeysSettings', () =>
  pageModule('ApiKeysSettings')
);
vi.mock('./pages/workspaces/ConnectedAppsSettings', () =>
  pageModule('ConnectedAppsSettings')
);
vi.mock('./pages/workspaces/McpAndCliSettings', () =>
  pageModule('McpAndCliSettings')
);
vi.mock('./pages/workspaces/AgentsSettings', () =>
  pageModule('AgentsSettings')
);
vi.mock('./pages/workspaces/AgentProfilesSettings', () =>
  pageModule('AgentProfilesSettings')
);
vi.mock('./pages/workspaces/ShareLinksSettings', () =>
  pageModule('ShareLinksSettings')
);
vi.mock('./pages/workspaces/IntegrationsSettings', () =>
  pageModule('IntegrationsSettings')
);
vi.mock('./pages/workspaces/ExportSettings', () =>
  pageModule('ExportSettings')
);
vi.mock('./pages/workspaces/ImportSettings', () =>
  pageModule('ImportSettings')
);
vi.mock('./pages/workspaces/SecuritySettings', () =>
  pageModule('SecuritySettings')
);
vi.mock('./pages/workspaces/FeaturesSettings', () =>
  pageModule('FeaturesSettings')
);
vi.mock('./pages/workspaces/AuditLogSettings', () =>
  pageModule('AuditLogSettings')
);
vi.mock('./pages/workspaces/NotificationsSettings', () =>
  pageModule('NotificationsSettings')
);
vi.mock('./pages/workspaces/ProfileSettings', () =>
  pageModule('ProfileSettings')
);
vi.mock('./pages/workspaces/PreferencesSettings', () =>
  pageModule('PreferencesSettings')
);
vi.mock('./pages/workspaces/AccountSecuritySettings', () =>
  pageModule('AccountSecuritySettings')
);
vi.mock('./pages/teams/TeamSettings', () => pageModule('TeamSettings'));
vi.mock('./pages/planning/Cycles', () => pageModule('Cycles'));
vi.mock('./pages/planning/CurrentCycle', () => pageModule('CurrentCycle'));
vi.mock('./pages/planning/CycleDetail', () => pageModule('CycleDetail'));
vi.mock('./pages/releases/Releases', () => pageModule('Releases'));
vi.mock('./pages/releases/ReleaseDetail', () => pageModule('ReleaseDetail'));
vi.mock('./pages/teams/TeamDocuments', () => pageModule('TeamDocuments'));
vi.mock('./pages/planning/DocumentDetail', () => pageModule('DocumentDetail'));
vi.mock('./pages/teams/Standup', () => pageModule('Standup'));
vi.mock('./pages/views/Views', () => pageModule('Views'));
vi.mock('./pages/planning/Projects', () => pageModule('Projects'));
vi.mock('./pages/planning/ProjectDetail', () => pageModule('ProjectDetail'));
vi.mock('./pages/planning/Initiatives', () => pageModule('Initiatives'));
vi.mock('./pages/planning/InitiativeDetail', () =>
  pageModule('InitiativeDetail')
);
vi.mock('./pages/planning/Customers', () => pageModule('Customers'));
vi.mock('./pages/planning/CustomerDetail', () => pageModule('CustomerDetail'));
vi.mock('./pages/search/Search', () => pageModule('Search'));
vi.mock('./pages/inbox/Inbox', () => pageModule('Inbox'));
vi.mock('./pages/reviews/Reviews', () => pageModule('Reviews'));
vi.mock('./pages/pulse/Pulse', () => pageModule('Pulse'));
vi.mock('./pages/planning/Roadmap', () => pageModule('Roadmap'));
vi.mock('./pages/views/NewView', () => pageModule('NewView'));
vi.mock('./pages/views/DashboardDetail', () => pageModule('DashboardDetail'));
vi.mock('./pages/views/ViewDetail', () => pageModule('ViewDetail'));
vi.mock('./pages/members/MemberDetail', () => pageModule('MemberDetail'));
vi.mock('./pages/teams/TeamArchive', () => pageModule('TeamArchive'));
vi.mock('./pages/teams/TeamTrash', () => pageModule('TeamTrash'));
vi.mock('./pages/teams/TeamTriage', () => pageModule('TeamTriage'));
vi.mock('./components/routes/GuestRoute', outletModule);
vi.mock('./components/routes/ProtectedRoute', outletModule);
vi.mock('./components/routes/LegacyTeamRedirect', () =>
  pageModule('LegacyTeamRedirect')
);
vi.mock('./components/routes/ShellRoutes', async () => {
  const { Outlet } = await import('react-router-dom');
  return { ShellPublicRoute: Outlet, ShellGuestGate: Outlet };
});

/**
 * Imports the app afresh and opens it at a deep link.
 *
 * @param path - The address to open.
 */
const openAt = async (path: string): Promise<void> => {
  const { default: App } = await import('./App');
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>
  );
};

/**
 * Whether the page's loading state is showing, as the cold start screen or as
 * the spinner.
 *
 * @returns True while a page is loading.
 */
const isLoading = (): boolean =>
  screen
    .queryAllByRole('status')
    .some(
      (status) =>
        status.getAttribute('aria-label') === PAGE_LOADING_LABEL ||
        (status.textContent ?? '').includes(PAGE_LOADING_LABEL)
    );

beforeEach(() => {
  vi.resetModules();
});

describe('lazy routes', () => {
  it.each([
    ['/invites/accept', 'AcceptInvite'],
    ['/join', 'JoinWorkspace'],
    ['/security', 'Security'],
    ['/app-access', 'AppAccess'],
    ['/verify-email', 'VerifyEmail'],
    ['/verify-email-change', 'VerifyEmailChange'],
    ['/admin/github-app', 'GithubApp'],
    ['/admin/github-app/created', 'GithubAppCreated'],
    ['/shared/share-token', 'SharedView'],
    ['/desktop-handoff', 'DesktopHandoff'],
    ['/account-deleted', 'AccountDeleted'],
    ['/workspaces/new', 'CreateWorkspace'],
    ['/w/acme/settings', 'WorkspaceSettings'],
    ['/w/acme/settings/teams', 'TeamsSettings'],
    ['/w/acme/settings/workflow', 'WorkspaceWorkflowSettings'],
    ['/w/acme/settings/labels', 'WorkspaceLabelsSettings'],
    ['/w/acme/settings/project-labels', 'ProjectLabelsSettings'],
    ['/w/acme/settings/emoji', 'CustomEmojiSettings'],
    ['/w/acme/settings/project-statuses', 'ProjectStatusesSettings'],
    ['/w/acme/settings/customers', 'CustomersSettings'],
    ['/w/acme/settings/templates', 'WorkspaceTemplatesSettings'],
    ['/w/acme/settings/billing', 'BillingSettings'],
    ['/w/acme/settings/api-keys', 'ApiKeysSettings'],
    ['/w/acme/settings/connected-apps', 'ConnectedAppsSettings'],
    ['/w/acme/settings/mcp-and-cli', 'McpAndCliSettings'],
    ['/w/acme/settings/agents', 'AgentsSettings'],
    ['/w/acme/settings/agent-profiles', 'AgentProfilesSettings'],
    ['/w/acme/settings/share-links', 'ShareLinksSettings'],
    ['/w/acme/settings/integrations', 'IntegrationsSettings'],
    ['/w/acme/settings/export', 'ExportSettings'],
    ['/w/acme/settings/import', 'ImportSettings'],
    ['/w/acme/settings/security', 'SecuritySettings'],
    ['/w/acme/settings/features', 'FeaturesSettings'],
    ['/w/acme/settings/audit-log', 'AuditLogSettings'],
    ['/w/acme/settings/notifications', 'NotificationsSettings'],
    ['/w/acme/settings/account/profile', 'ProfileSettings'],
    ['/w/acme/settings/account/preferences', 'PreferencesSettings'],
    ['/w/acme/settings/account/security', 'AccountSecuritySettings'],
    ['/w/acme/team/ENG/settings', 'TeamSettings'],
    ['/w/acme/team/ENG/archive', 'TeamArchive'],
    ['/w/acme/team/ENG/trash', 'TeamTrash'],
    ['/w/acme/team/ENG/triage', 'TeamTriage'],
    ['/w/acme/team/ENG/cycles', 'Cycles'],
    ['/w/acme/team/ENG/cycles/current', 'CurrentCycle'],
    ['/w/acme/team/ENG/cycles/cycle-1', 'CycleDetail'],
    ['/w/acme/team/ENG/releases', 'Releases'],
    ['/w/acme/team/ENG/releases/release-1', 'ReleaseDetail'],
    ['/w/acme/team/ENG/documents', 'TeamDocuments'],
    ['/w/acme/documents/doc-1', 'DocumentDetail'],
    ['/w/acme/team/ENG/standup', 'Standup'],
    ['/w/acme/team/ENG/views', 'Views'],
    ['/w/acme/projects', 'Projects'],
    ['/w/acme/projects/project-1', 'ProjectDetail'],
    ['/w/acme/initiatives', 'Initiatives'],
    ['/w/acme/initiatives/initiative-1', 'InitiativeDetail'],
    ['/w/acme/customers', 'Customers'],
    ['/w/acme/customers/customer-1', 'CustomerDetail'],
    ['/w/acme/search', 'Search'],
    ['/w/acme/inbox', 'Inbox'],
    ['/w/acme/reviews', 'Reviews'],
    ['/w/acme/pulse', 'Pulse'],
    ['/w/acme/roadmap', 'Roadmap'],
    ['/w/acme/views', 'Views'],
    ['/w/acme/views/new', 'NewView'],
    ['/w/acme/views/dashboards/dash-1', 'DashboardDetail'],
    ['/w/acme/views/view-1', 'ViewDetail'],
    ['/w/acme/members/user-1', 'MemberDetail'],
  ])('%s shows the loading state, then the %s page', async (path, name) => {
    await openAt(path);

    expect(isLoading()).toBe(true);
    expect(screen.queryByText(`${name} page`)).not.toBeInTheDocument();
    expect(await screen.findByText(`${name} page`)).toBeInTheDocument();
    expect(isLoading()).toBe(false);
  });
});

describe('eager routes', () => {
  it.each([
    ['/', 'Landing'],
    ['/privacy', 'Privacy'],
    ['/pricing', 'Pricing'],
    ['/login', 'Login'],
    ['/workspaces', 'Workspaces'],
    ['/w/acme', 'WorkspaceHome'],
    ['/w/acme/team/ENG', 'Team'],
    ['/w/acme/team/ENG/board', 'Board'],
    ['/w/acme/issues', 'MyIssues'],
    ['/w/acme/issues/ENG-1', 'IssueDetail'],
    ['/w/acme/new', 'NewIssue'],
    ['/nowhere', 'NotFound'],
  ])('%s draws the %s page in the first render', async (path, name) => {
    await openAt(path);

    expect(screen.getByText(`${name} page`)).toBeInTheDocument();
    expect(isLoading()).toBe(false);
  });
});
