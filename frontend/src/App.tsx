/**
 * The route table. `/` is the public home page, which forwards a signed in
 * visitor to their workspaces. Guest routes sit behind `GuestRoute`, the authenticated
 * pages behind `ProtectedRoute`, and everything under `/w/:slug` behind the
 * workspace provider that resolves the slug.
 *
 * `/admin/github-app` is the platform admin's GitHub App page. It sits behind
 * `ProtectedRoute` like any signed in page, and the API answers anyone who is
 * not a platform admin with the same 404 as a path this application does not
 * serve, which the page renders as not found.
 *
 * `/shared/:token` sits outside both, because a reader holding a share token
 * has no session to protect and no workspace slug to resolve. Putting it inside
 * either would make an anonymous read depend on who was asking.
 *
 * Every page under `/w/:slug` sits inside the pathless `WorkspaceLayout`
 * route, which holds what must outlive a page change: the shortcut registry,
 * the command palette, the peek pane and the create dialogs.
 *
 * `/privacy`, `/terms`, `/refunds`, `/pricing`, `/contact` and `/download`
 * also sit outside both, so the same pages answer a visitor, someone signing
 * up and a signed in member. The build prerenders them, and `/`, into static
 * HTML. Inside the desktop and mobile apps `ShellPublicRoute` opens them in
 * the system browser instead, and `/` starts on sign in or the workspace.
 *
 * `/verify-email-change` sits outside both too, because an email change link
 * is opened from the new mailbox, possibly in a browser with no session.
 *
 * `/desktop-handoff` sits outside both as well. It sends a signed out visitor
 * to sign in itself, with the desktop app's request in `returnTo`, because the
 * protected guard would drop the query that carries it.
 *
 * `new` and `team/:keyPrefix/new` open the create issue dialog prefilled from
 * the query, then replace themselves with the workspace home or the team's
 * issues. A signed out visitor is sent to sign in with the whole link in
 * `returnTo`, so the prefilled dialog survives the round trip.
 *
 * The `p/:keyPrefix` paths were what teams lived under before they were called
 * teams. They stay as redirects rather than being removed, because they are in
 * bookmarks and in links people have already sent each other.
 *
 * Only the shell, the public and sign in pages, the workspace home and the
 * issue views (a team's list and board, an issue, my issues and new issue)
 * are in the entry chunk. Every other page is its own chunk, loaded when its
 * route first renders, so a cold load parses only what most visits open. The
 * public pages stay in the entry because the build prerenders them and the
 * app mounts over that markup without a loading screen in between. Inside a
 * workspace, the pages most often opened next are fetched while the browser
 * is idle.
 */

import type React from 'react';
import { Route, Routes } from 'react-router-dom';
import GuestRoute from './components/routes/GuestRoute';
import ProtectedRoute from './components/routes/ProtectedRoute';
import LegacyTeamRedirect from './components/routes/LegacyTeamRedirect';
import {
  ShellGuestGate,
  ShellPublicRoute,
} from './components/routes/ShellRoutes';
import SettingsLayout from './components/workspace/SettingsLayout';
import WorkspaceLayout from './components/workspace/WorkspaceLayout';
import WorkspaceProvider from './contexts/WorkspaceContext';
import ForgotPassword from './pages/authentication/ForgotPassword';
import Login from './pages/authentication/Login';
import Register from './pages/authentication/Register';
import ResetPassword from './pages/authentication/ResetPassword';
import Board from './pages/board/Board';
import FeatureGate from './components/workspace/FeatureGate';
import Landing from './pages/landing/Landing';
import Privacy from './pages/legal/Privacy';
import Refunds from './pages/legal/Refunds';
import Terms from './pages/legal/Terms';
import Contact from './pages/contact/Contact';
import Download from './pages/download/Download';
import Pricing from './pages/pricing/Pricing';
import IssueDetail from './pages/issues/IssueDetail';
import MyIssues from './pages/issues/MyIssues';
import NewIssue from './pages/issues/NewIssue';
import NotFound from './pages/NotFound';
import {
  ACCOUNT_DELETED_PATH,
  CONTACT_PATH,
  DESKTOP_HANDOFF_PATH,
  DOWNLOAD_PATH,
  PRICING_PATH,
  PRIVACY_PATH,
  REFUNDS_PATH,
  TERMS_PATH,
} from './lib/paths';
import Team from './pages/teams/Team';
import WorkspaceHome from './pages/workspaces/WorkspaceHome';
import Workspaces from './pages/workspaces/Workspaces';
import { VERIFY_EMAIL_CHANGE_PATH } from '@webbpulse/auth';
import LazyRoute, { IdlePrefetch } from './components/routes/LazyRoute';
import { lazyPage } from './lib/lazyPage';

const AcceptInvite = lazyPage(() => import('./pages/invites/AcceptInvite'));
const JoinWorkspace = lazyPage(() => import('./pages/invites/JoinWorkspace'));
const Security = lazyPage(() => import('./pages/authentication/Security'));
const AppAccess = lazyPage(() => import('./pages/apps/AppAccess'));
const VerifyEmail = lazyPage(
  () => import('./pages/authentication/VerifyEmail')
);
const VerifyEmailChange = lazyPage(
  () => import('./pages/authentication/VerifyEmailChange')
);
const GithubApp = lazyPage(() => import('./pages/admin/GithubApp'));
const GithubAppCreated = lazyPage(
  () => import('./pages/admin/GithubAppCreated')
);
const SharedView = lazyPage(() => import('./pages/shared/SharedView'));
const DesktopHandoff = lazyPage(() => import('./pages/desktop/DesktopHandoff'));
const AccountDeleted = lazyPage(
  () => import('./pages/authentication/AccountDeleted')
);
const CreateWorkspace = lazyPage(
  () => import('./pages/workspaces/CreateWorkspace')
);
const WorkspaceSettings = lazyPage(
  () => import('./pages/workspaces/WorkspaceSettings')
);
const TeamsSettings = lazyPage(
  () => import('./pages/workspaces/TeamsSettings')
);
const WorkspaceWorkflowSettings = lazyPage(
  () => import('./pages/workspaces/WorkspaceWorkflowSettings')
);
const WorkspaceLabelsSettings = lazyPage(
  () => import('./pages/workspaces/WorkspaceLabelsSettings')
);
const ProjectLabelsSettings = lazyPage(
  () => import('./pages/workspaces/ProjectLabelsSettings')
);
const CustomEmojiSettings = lazyPage(
  () => import('./pages/workspaces/CustomEmojiSettings')
);
const ProjectStatusesSettings = lazyPage(
  () => import('./pages/workspaces/ProjectStatusesSettings')
);
const CustomersSettings = lazyPage(
  () => import('./pages/workspaces/CustomersSettings')
);
const WorkspaceTemplatesSettings = lazyPage(
  () => import('./pages/workspaces/WorkspaceTemplatesSettings')
);
const BillingSettings = lazyPage(
  () => import('./pages/workspaces/BillingSettings')
);
const ApiKeysSettings = lazyPage(
  () => import('./pages/workspaces/ApiKeysSettings')
);
const ConnectedAppsSettings = lazyPage(
  () => import('./pages/workspaces/ConnectedAppsSettings')
);
const McpAndCliSettings = lazyPage(
  () => import('./pages/workspaces/McpAndCliSettings')
);
const AgentsSettings = lazyPage(
  () => import('./pages/workspaces/AgentsSettings')
);
const AgentProfilesSettings = lazyPage(
  () => import('./pages/workspaces/AgentProfilesSettings')
);
const ShareLinksSettings = lazyPage(
  () => import('./pages/workspaces/ShareLinksSettings')
);
const IntegrationsSettings = lazyPage(
  () => import('./pages/workspaces/IntegrationsSettings')
);
const ExportSettings = lazyPage(
  () => import('./pages/workspaces/ExportSettings')
);
const ImportSettings = lazyPage(
  () => import('./pages/workspaces/ImportSettings')
);
const SecuritySettings = lazyPage(
  () => import('./pages/workspaces/SecuritySettings')
);
const FeaturesSettings = lazyPage(
  () => import('./pages/workspaces/FeaturesSettings')
);
const AuditLogSettings = lazyPage(
  () => import('./pages/workspaces/AuditLogSettings')
);
const NotificationsSettings = lazyPage(
  () => import('./pages/workspaces/NotificationsSettings')
);
const ProfileSettings = lazyPage(
  () => import('./pages/workspaces/ProfileSettings')
);
const PreferencesSettings = lazyPage(
  () => import('./pages/workspaces/PreferencesSettings')
);
const AccountSecuritySettings = lazyPage(
  () => import('./pages/workspaces/AccountSecuritySettings')
);
const TeamSettings = lazyPage(() => import('./pages/teams/TeamSettings'));
const Cycles = lazyPage(() => import('./pages/planning/Cycles'));
const CurrentCycle = lazyPage(() => import('./pages/planning/CurrentCycle'));
const CycleDetail = lazyPage(() => import('./pages/planning/CycleDetail'));
const Releases = lazyPage(() => import('./pages/releases/Releases'));
const ReleaseDetail = lazyPage(() => import('./pages/releases/ReleaseDetail'));
const TeamDocuments = lazyPage(() => import('./pages/teams/TeamDocuments'));
const DocumentDetail = lazyPage(
  () => import('./pages/planning/DocumentDetail')
);
const Standup = lazyPage(() => import('./pages/teams/Standup'));
const Views = lazyPage(() => import('./pages/views/Views'));
const Projects = lazyPage(() => import('./pages/planning/Projects'));
const ProjectDetail = lazyPage(() => import('./pages/planning/ProjectDetail'));
const Initiatives = lazyPage(() => import('./pages/planning/Initiatives'));
const InitiativeDetail = lazyPage(
  () => import('./pages/planning/InitiativeDetail')
);
const Customers = lazyPage(() => import('./pages/planning/Customers'));
const CustomerDetail = lazyPage(
  () => import('./pages/planning/CustomerDetail')
);
const Search = lazyPage(() => import('./pages/search/Search'));
const Inbox = lazyPage(() => import('./pages/inbox/Inbox'));
const Reviews = lazyPage(() => import('./pages/reviews/Reviews'));
const Pulse = lazyPage(() => import('./pages/pulse/Pulse'));
const Roadmap = lazyPage(() => import('./pages/planning/Roadmap'));
const NewView = lazyPage(() => import('./pages/views/NewView'));
const DashboardDetail = lazyPage(() => import('./pages/views/DashboardDetail'));
const ViewDetail = lazyPage(() => import('./pages/views/ViewDetail'));
const MemberDetail = lazyPage(() => import('./pages/members/MemberDetail'));
const TeamArchive = lazyPage(() => import('./pages/teams/TeamArchive'));
const TeamTrash = lazyPage(() => import('./pages/teams/TeamTrash'));
const TeamTriage = lazyPage(() => import('./pages/teams/TeamTriage'));

/**
 * The pages someone is most likely to open next from a workspace, fetched
 * while the browser is idle so the first visit to each draws at once.
 */
const LIKELY_NEXT_PAGES = [
  Inbox,
  Reviews,
  TeamTriage,
  Cycles,
  CurrentCycle,
  Projects,
  ProjectDetail,
  Views,
  ViewDetail,
  Search,
] as const;

/** Maps every path this application serves onto its page. */
const App: React.FC = () => (
  <Routes>
    <Route path="/" element={<Landing />} />
    <Route element={<ShellPublicRoute />}>
      <Route path={PRIVACY_PATH} element={<Privacy />} />
      <Route path={TERMS_PATH} element={<Terms />} />
      <Route path={REFUNDS_PATH} element={<Refunds />} />
      <Route path={PRICING_PATH} element={<Pricing />} />
      <Route path={CONTACT_PATH} element={<Contact />} />
      <Route path={DOWNLOAD_PATH} element={<Download />} />
    </Route>
    <Route
      path={ACCOUNT_DELETED_PATH}
      element={<LazyRoute page={AccountDeleted} fallback="splash" />}
    />
    <Route
      path={DESKTOP_HANDOFF_PATH}
      element={<LazyRoute page={DesktopHandoff} fallback="splash" />}
    />

    <Route element={<GuestRoute />}>
      <Route element={<ShellGuestGate />}>
        <Route path="/login" element={<Login />} />
        <Route path="/register" element={<Register />} />
        <Route path="/forgot-password" element={<ForgotPassword />} />
        <Route path="/reset-password" element={<ResetPassword />} />
      </Route>
    </Route>

    <Route
      path="/shared/:token"
      element={<LazyRoute page={SharedView} fallback="splash" />}
    />

    <Route
      path="/verify-email"
      element={<LazyRoute page={VerifyEmail} fallback="splash" />}
    />
    <Route
      path={VERIFY_EMAIL_CHANGE_PATH}
      element={<LazyRoute page={VerifyEmailChange} fallback="splash" />}
    />
    <Route
      path="/invites/accept"
      element={<LazyRoute page={AcceptInvite} fallback="splash" />}
    />
    <Route
      path="/join"
      element={<LazyRoute page={JoinWorkspace} fallback="splash" />}
    />

    <Route element={<ProtectedRoute />}>
      <Route path="/workspaces" element={<Workspaces />} />
      <Route
        path="/workspaces/new"
        element={<LazyRoute page={CreateWorkspace} fallback="splash" />}
      />
      <Route
        path="/security"
        element={<LazyRoute page={Security} fallback="splash" />}
      />
      <Route
        path="/app-access"
        element={<LazyRoute page={AppAccess} fallback="splash" />}
      />
      <Route
        path="/admin/github-app"
        element={<LazyRoute page={GithubApp} fallback="splash" />}
      />
      <Route
        path="/admin/github-app/created"
        element={<LazyRoute page={GithubAppCreated} fallback="splash" />}
      />

      <Route path="/w/:slug" element={<WorkspaceProvider />}>
        <Route element={<IdlePrefetch pages={LIKELY_NEXT_PAGES} />}>
          <Route element={<WorkspaceLayout />}>
            <Route index element={<WorkspaceHome />} />

            <Route element={<SettingsLayout />}>
              <Route
                path="settings"
                element={<LazyRoute page={WorkspaceSettings} />}
              />
              <Route
                path="settings/teams"
                element={<LazyRoute page={TeamsSettings} />}
              />
              <Route
                path="settings/workflow"
                element={<LazyRoute page={WorkspaceWorkflowSettings} />}
              />
              <Route
                path="settings/labels"
                element={<LazyRoute page={WorkspaceLabelsSettings} />}
              />
              <Route
                path="settings/project-labels"
                element={<LazyRoute page={ProjectLabelsSettings} />}
              />
              <Route
                path="settings/emoji"
                element={<LazyRoute page={CustomEmojiSettings} />}
              />
              <Route
                path="settings/project-statuses"
                element={<LazyRoute page={ProjectStatusesSettings} />}
              />
              <Route
                path="settings/customers"
                element={<LazyRoute page={CustomersSettings} />}
              />
              <Route
                path="settings/templates"
                element={<LazyRoute page={WorkspaceTemplatesSettings} />}
              />
              <Route
                path="settings/billing"
                element={<LazyRoute page={BillingSettings} />}
              />
              <Route
                path="settings/api-keys"
                element={<LazyRoute page={ApiKeysSettings} />}
              />
              <Route
                path="settings/connected-apps"
                element={<LazyRoute page={ConnectedAppsSettings} />}
              />
              <Route
                path="settings/mcp-and-cli"
                element={<LazyRoute page={McpAndCliSettings} />}
              />
              <Route
                path="settings/agents"
                element={<LazyRoute page={AgentsSettings} />}
              />
              <Route
                path="settings/agent-profiles"
                element={<LazyRoute page={AgentProfilesSettings} />}
              />
              <Route
                path="settings/share-links"
                element={<LazyRoute page={ShareLinksSettings} />}
              />
              <Route
                path="settings/integrations"
                element={<LazyRoute page={IntegrationsSettings} />}
              />
              <Route
                path="settings/export"
                element={<LazyRoute page={ExportSettings} />}
              />
              <Route
                path="settings/import"
                element={<LazyRoute page={ImportSettings} />}
              />
              <Route
                path="settings/security"
                element={<LazyRoute page={SecuritySettings} />}
              />
              <Route
                path="settings/features"
                element={<LazyRoute page={FeaturesSettings} />}
              />
              <Route
                path="settings/audit-log"
                element={<LazyRoute page={AuditLogSettings} />}
              />
              <Route
                path="settings/notifications"
                element={<LazyRoute page={NotificationsSettings} />}
              />
              <Route
                path="settings/account/profile"
                element={<LazyRoute page={ProfileSettings} />}
              />
              <Route
                path="settings/account/preferences"
                element={<LazyRoute page={PreferencesSettings} />}
              />
              <Route
                path="settings/account/security"
                element={<LazyRoute page={AccountSecuritySettings} />}
              />
              <Route
                path="team/:keyPrefix/settings"
                element={<LazyRoute page={TeamSettings} />}
              />
            </Route>

            <Route path="new" element={<NewIssue />} />
            <Route path="team/:keyPrefix/new" element={<NewIssue />} />
            <Route path="team/:keyPrefix" element={<Team />} />
            <Route path="team/:keyPrefix/board" element={<Board />} />
            <Route
              path="team/:keyPrefix/archive"
              element={<LazyRoute page={TeamArchive} />}
            />
            <Route
              path="team/:keyPrefix/trash"
              element={<LazyRoute page={TeamTrash} />}
            />
            <Route
              path="team/:keyPrefix/triage"
              element={<LazyRoute page={TeamTriage} />}
            />
            <Route
              path="team/:keyPrefix/cycles"
              element={<LazyRoute page={Cycles} />}
            />
            <Route
              path="team/:keyPrefix/cycles/current"
              element={<LazyRoute page={CurrentCycle} />}
            />
            <Route
              path="team/:keyPrefix/cycles/:cycleId"
              element={<LazyRoute page={CycleDetail} />}
            />
            <Route element={<FeatureGate feature="releases" />}>
              <Route
                path="team/:keyPrefix/releases"
                element={<LazyRoute page={Releases} />}
              />
              <Route
                path="team/:keyPrefix/releases/:releaseId"
                element={<LazyRoute page={ReleaseDetail} />}
              />
            </Route>
            <Route element={<FeatureGate feature="documents" />}>
              <Route
                path="team/:keyPrefix/documents"
                element={<LazyRoute page={TeamDocuments} />}
              />
              <Route
                path="documents/:documentId"
                element={<LazyRoute page={DocumentDetail} />}
              />
            </Route>
            <Route
              path="team/:keyPrefix/standup"
              element={<LazyRoute page={Standup} />}
            />
            <Route
              path="team/:keyPrefix/views"
              element={<LazyRoute page={Views} />}
            />

            <Route path="projects" element={<LazyRoute page={Projects} />} />
            <Route
              path="projects/:id"
              element={<LazyRoute page={ProjectDetail} />}
            />
            <Route element={<FeatureGate feature="initiatives" />}>
              <Route
                path="initiatives"
                element={<LazyRoute page={Initiatives} />}
              />
              <Route
                path="initiatives/:id"
                element={<LazyRoute page={InitiativeDetail} />}
              />
            </Route>
            <Route element={<FeatureGate feature="customers" />}>
              <Route
                path="customers"
                element={<LazyRoute page={Customers} />}
              />
              <Route
                path="customers/:customerId"
                element={<LazyRoute page={CustomerDetail} />}
              />
            </Route>

            <Route path="issues" element={<MyIssues />} />
            <Route path="issues/:key" element={<IssueDetail />} />
            <Route path="search" element={<LazyRoute page={Search} />} />
            <Route path="inbox" element={<LazyRoute page={Inbox} />} />
            <Route path="reviews" element={<LazyRoute page={Reviews} />} />
            <Route element={<FeatureGate feature="pulse" />}>
              <Route path="pulse" element={<LazyRoute page={Pulse} />} />
            </Route>
            <Route path="roadmap" element={<LazyRoute page={Roadmap} />} />
            <Route path="views" element={<LazyRoute page={Views} />} />
            <Route path="views/new" element={<LazyRoute page={NewView} />} />
            <Route
              path="views/dashboards/:dashboardId"
              element={<LazyRoute page={DashboardDetail} />}
            />
            <Route
              path="views/:viewId"
              element={<LazyRoute page={ViewDetail} />}
            />
            <Route
              path="members/:userId"
              element={<LazyRoute page={MemberDetail} />}
            />

            <Route path="p/:keyPrefix" element={<LegacyTeamRedirect />} />
            <Route
              path="p/:keyPrefix/board"
              element={<LegacyTeamRedirect to="board" />}
            />
            <Route
              path="p/:keyPrefix/cycles"
              element={<LegacyTeamRedirect to="cycles" />}
            />
            <Route
              path="p/:keyPrefix/milestones"
              element={<LegacyTeamRedirect to="projects" />}
            />
          </Route>
        </Route>
      </Route>
    </Route>

    <Route path="*" element={<NotFound />} />
  </Routes>
);

export default App;
