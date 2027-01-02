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
 * `/shared` sits outside both, because a reader holding a share token has no
 * session to protect and no workspace slug to resolve. `/shared/:token` is the
 * address of links sent before the token moved to the fragment. Putting it inside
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
 * Only the shell and the pages a first load lands on are in the entry chunk:
 * the public and sign in pages, the workspace list and home, and the team
 * issue list, board, issue and my issues pages. Every other page is a
 * `lazyPage` that loads its own chunk on first visit, and a few likely next
 * pages are prefetched once the first view has loaded and gone quiet. A lazy
 * page under `/w/:slug` suspends inside the workspace layout's content area,
 * so the sidebar stays on screen while its chunk loads.
 *
 * The `p/:keyPrefix` paths were what teams lived under before they were called
 * teams. They stay as redirects rather than being removed, because they are in
 * bookmarks and in links people have already sent each other.
 */

import type React from 'react';
import { Suspense, useEffect } from 'react';
import {
  createRoutesFromElements,
  Route,
  Routes,
  useLocation,
} from 'react-router-dom';
import {
  lazyPage,
  preloadMatchedPages,
  prefetchWhenIdle,
} from './lib/lazyPage';
import Spinner from './components/ui/spinner';
import GuestRoute from './components/routes/GuestRoute';
import ProtectedRoute from './components/routes/ProtectedRoute';
import LegacyTeamRedirect from './components/routes/LegacyTeamRedirect';
import {
  ShellGuestGate,
  ShellPublicRoute,
} from './components/routes/ShellRoutes';
import { PurchaseRoute } from './components/billing/PurchaseOnly';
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

const SettingsLayout = lazyPage(
  () => import('./components/workspace/SettingsLayout')
);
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
const CurrentCycle = lazyPage(() => import('./pages/planning/CurrentCycle'));
const CycleDetail = lazyPage(() => import('./pages/planning/CycleDetail'));
const Cycles = lazyPage(() => import('./pages/planning/Cycles'));
const Standup = lazyPage(() => import('./pages/teams/Standup'));
const DocumentDetail = lazyPage(
  () => import('./pages/planning/DocumentDetail')
);
const CustomerDetail = lazyPage(
  () => import('./pages/planning/CustomerDetail')
);
const Customers = lazyPage(() => import('./pages/planning/Customers'));
const InitiativeDetail = lazyPage(
  () => import('./pages/planning/InitiativeDetail')
);
const Initiatives = lazyPage(() => import('./pages/planning/Initiatives'));
const ProjectDetail = lazyPage(() => import('./pages/planning/ProjectDetail'));
const Projects = lazyPage(() => import('./pages/planning/Projects'));
const Roadmap = lazyPage(() => import('./pages/planning/Roadmap'));
const ReleaseDetail = lazyPage(() => import('./pages/releases/ReleaseDetail'));
const Releases = lazyPage(() => import('./pages/releases/Releases'));
const Pulse = lazyPage(() => import('./pages/pulse/Pulse'));
const Reviews = lazyPage(() => import('./pages/reviews/Reviews'));
const Inbox = lazyPage(() => import('./pages/inbox/Inbox'));
const DesktopHandoff = lazyPage(() => import('./pages/desktop/DesktopHandoff'));
const AccountDeleted = lazyPage(
  () => import('./pages/authentication/AccountDeleted')
);
const TeamArchive = lazyPage(() => import('./pages/teams/TeamArchive'));
const TeamTrash = lazyPage(() => import('./pages/teams/TeamTrash'));
const TeamDocuments = lazyPage(() => import('./pages/teams/TeamDocuments'));
const TeamTriage = lazyPage(() => import('./pages/teams/TeamTriage'));
const TeamSettings = lazyPage(() => import('./pages/teams/TeamSettings'));
const Search = lazyPage(() => import('./pages/search/Search'));
const SharedView = lazyPage(() => import('./pages/shared/SharedView'));
const DashboardDetail = lazyPage(() => import('./pages/views/DashboardDetail'));
const NewView = lazyPage(() => import('./pages/views/NewView'));
const ViewDetail = lazyPage(() => import('./pages/views/ViewDetail'));
const Views = lazyPage(() => import('./pages/views/Views'));
const CreateWorkspace = lazyPage(
  () => import('./pages/workspaces/CreateWorkspace')
);
const WorkspaceSettings = lazyPage(
  () => import('./pages/workspaces/WorkspaceSettings')
);
const AgentsSettings = lazyPage(
  () => import('./pages/workspaces/AgentsSettings')
);
const ApiKeysSettings = lazyPage(
  () => import('./pages/workspaces/ApiKeysSettings')
);
const BillingSettings = lazyPage(
  () => import('./pages/workspaces/BillingSettings')
);
const ConnectedAppsSettings = lazyPage(
  () => import('./pages/workspaces/ConnectedAppsSettings')
);
const AgentProfilesSettings = lazyPage(
  () => import('./pages/workspaces/AgentProfilesSettings')
);
const McpAndCliSettings = lazyPage(
  () => import('./pages/workspaces/McpAndCliSettings')
);
const NotificationsSettings = lazyPage(
  () => import('./pages/workspaces/NotificationsSettings')
);
const ShareLinksSettings = lazyPage(
  () => import('./pages/workspaces/ShareLinksSettings')
);
const ExportSettings = lazyPage(
  () => import('./pages/workspaces/ExportSettings')
);
const IntegrationsSettings = lazyPage(
  () => import('./pages/workspaces/IntegrationsSettings')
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
const WorkspaceWorkflowSettings = lazyPage(
  () => import('./pages/workspaces/WorkspaceWorkflowSettings')
);
const TeamsSettings = lazyPage(
  () => import('./pages/workspaces/TeamsSettings')
);
const PreferencesSettings = lazyPage(
  () => import('./pages/workspaces/PreferencesSettings')
);
const ProfileSettings = lazyPage(
  () => import('./pages/workspaces/ProfileSettings')
);
const AccountSecuritySettings = lazyPage(
  () => import('./pages/workspaces/AccountSecuritySettings')
);
const MemberDetail = lazyPage(() => import('./pages/members/MemberDetail'));

/**
 * The pages a person most often opens after their first view, warmed in this
 * order once the first view has loaded and gone quiet.
 */
const LIKELY_NEXT_PAGES = [Inbox, Reviews, Projects, Views, Cycles, TeamTriage];

/** The route table itself. */
const ROUTES = (
  <>
    <Route path="/" element={<Landing />} />
    <Route element={<PurchaseRoute />}>
      <Route element={<ShellPublicRoute />}>
        <Route path={PRICING_PATH} element={<Pricing />} />
      </Route>
    </Route>
    <Route element={<ShellPublicRoute />}>
      <Route path={PRIVACY_PATH} element={<Privacy />} />
      <Route path={TERMS_PATH} element={<Terms />} />
      <Route path={REFUNDS_PATH} element={<Refunds />} />
      <Route path={CONTACT_PATH} element={<Contact />} />
      <Route path={DOWNLOAD_PATH} element={<Download />} />
    </Route>
    <Route path={ACCOUNT_DELETED_PATH} element={<AccountDeleted />} />
    <Route path={DESKTOP_HANDOFF_PATH} element={<DesktopHandoff />} />

    <Route element={<GuestRoute />}>
      <Route element={<ShellGuestGate />}>
        <Route path="/login" element={<Login />} />
        <Route path="/register" element={<Register />} />
        <Route path="/forgot-password" element={<ForgotPassword />} />
        <Route path="/reset-password" element={<ResetPassword />} />
      </Route>
    </Route>

    <Route path="/shared" element={<SharedView />} />
    <Route path="/shared/:token" element={<SharedView />} />

    <Route path="/verify-email" element={<VerifyEmail />} />
    <Route path={VERIFY_EMAIL_CHANGE_PATH} element={<VerifyEmailChange />} />
    <Route path="/invites/accept" element={<AcceptInvite />} />
    <Route path="/join" element={<JoinWorkspace />} />

    <Route element={<ProtectedRoute />}>
      <Route path="/workspaces" element={<Workspaces />} />
      <Route path="/workspaces/new" element={<CreateWorkspace />} />
      <Route path="/security" element={<Security />} />
      <Route path="/app-access" element={<AppAccess />} />
      <Route path="/admin/github-app" element={<GithubApp />} />
      <Route path="/admin/github-app/created" element={<GithubAppCreated />} />

      <Route path="/w/:slug" element={<WorkspaceProvider />}>
        <Route element={<WorkspaceLayout />}>
          <Route index element={<WorkspaceHome />} />

          <Route element={<SettingsLayout />}>
            <Route path="settings" element={<WorkspaceSettings />} />
            <Route path="settings/teams" element={<TeamsSettings />} />
            <Route
              path="settings/workflow"
              element={<WorkspaceWorkflowSettings />}
            />
            <Route
              path="settings/labels"
              element={<WorkspaceLabelsSettings />}
            />
            <Route
              path="settings/project-labels"
              element={<ProjectLabelsSettings />}
            />
            <Route path="settings/emoji" element={<CustomEmojiSettings />} />
            <Route
              path="settings/project-statuses"
              element={<ProjectStatusesSettings />}
            />
            <Route path="settings/customers" element={<CustomersSettings />} />
            <Route
              path="settings/templates"
              element={<WorkspaceTemplatesSettings />}
            />
            <Route path="settings/billing" element={<BillingSettings />} />
            <Route path="settings/api-keys" element={<ApiKeysSettings />} />
            <Route
              path="settings/connected-apps"
              element={<ConnectedAppsSettings />}
            />
            <Route
              path="settings/mcp-and-cli"
              element={<McpAndCliSettings />}
            />
            <Route path="settings/agents" element={<AgentsSettings />} />
            <Route
              path="settings/agent-profiles"
              element={<AgentProfilesSettings />}
            />
            <Route
              path="settings/share-links"
              element={<ShareLinksSettings />}
            />
            <Route
              path="settings/integrations"
              element={<IntegrationsSettings />}
            />
            <Route path="settings/export" element={<ExportSettings />} />
            <Route path="settings/import" element={<ImportSettings />} />
            <Route path="settings/security" element={<SecuritySettings />} />
            <Route path="settings/features" element={<FeaturesSettings />} />
            <Route path="settings/audit-log" element={<AuditLogSettings />} />
            <Route
              path="settings/notifications"
              element={<NotificationsSettings />}
            />
            <Route
              path="settings/account/profile"
              element={<ProfileSettings />}
            />
            <Route
              path="settings/account/preferences"
              element={<PreferencesSettings />}
            />
            <Route
              path="settings/account/security"
              element={<AccountSecuritySettings />}
            />
            <Route path="team/:keyPrefix/settings" element={<TeamSettings />} />
          </Route>

          <Route path="new" element={<NewIssue />} />
          <Route path="team/:keyPrefix/new" element={<NewIssue />} />
          <Route path="team/:keyPrefix" element={<Team />} />
          <Route path="team/:keyPrefix/board" element={<Board />} />
          <Route path="team/:keyPrefix/archive" element={<TeamArchive />} />
          <Route path="team/:keyPrefix/trash" element={<TeamTrash />} />
          <Route path="team/:keyPrefix/triage" element={<TeamTriage />} />
          <Route path="team/:keyPrefix/cycles" element={<Cycles />} />
          <Route
            path="team/:keyPrefix/cycles/current"
            element={<CurrentCycle />}
          />
          <Route
            path="team/:keyPrefix/cycles/:cycleId"
            element={<CycleDetail />}
          />
          <Route element={<FeatureGate feature="releases" />}>
            <Route path="team/:keyPrefix/releases" element={<Releases />} />
            <Route
              path="team/:keyPrefix/releases/:releaseId"
              element={<ReleaseDetail />}
            />
          </Route>
          <Route element={<FeatureGate feature="documents" />}>
            <Route
              path="team/:keyPrefix/documents"
              element={<TeamDocuments />}
            />
            <Route path="documents/:documentId" element={<DocumentDetail />} />
          </Route>
          <Route path="team/:keyPrefix/standup" element={<Standup />} />
          <Route path="team/:keyPrefix/views" element={<Views />} />

          <Route path="projects" element={<Projects />} />
          <Route path="projects/:id" element={<ProjectDetail />} />
          <Route element={<FeatureGate feature="initiatives" />}>
            <Route path="initiatives" element={<Initiatives />} />
            <Route path="initiatives/:id" element={<InitiativeDetail />} />
          </Route>
          <Route element={<FeatureGate feature="customers" />}>
            <Route path="customers" element={<Customers />} />
            <Route path="customers/:customerId" element={<CustomerDetail />} />
          </Route>

          <Route path="issues" element={<MyIssues />} />
          <Route path="issues/:key" element={<IssueDetail />} />
          <Route path="search" element={<Search />} />
          <Route path="inbox" element={<Inbox />} />
          <Route path="reviews" element={<Reviews />} />
          <Route element={<FeatureGate feature="pulse" />}>
            <Route path="pulse" element={<Pulse />} />
          </Route>
          <Route path="roadmap" element={<Roadmap />} />
          <Route path="views" element={<Views />} />
          <Route path="views/new" element={<NewView />} />
          <Route
            path="views/dashboards/:dashboardId"
            element={<DashboardDetail />}
          />
          <Route path="views/:viewId" element={<ViewDetail />} />
          <Route path="members/:userId" element={<MemberDetail />} />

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

    <Route path="*" element={<NotFound />} />
  </>
);

/** The same table as the matcher reads it. */
const ROUTE_OBJECTS = createRoutesFromElements(ROUTES);

/**
 * Maps every path this application serves onto its page. The root boundary
 * shows the page spinner for a lazy page outside the workspace while its chunk
 * loads; pages under `/w/:slug` suspend inside the workspace layout instead.
 *
 * The chunk of the page the URL names starts loading as the app mounts, beside
 * the session check rather than after it. A guarded page is not rendered until
 * the session is back, so left to render itself it would ask for its chunk,
 * and then its data, a full round trip later than it could.
 */
const App: React.FC = () => {
  const { pathname } = useLocation();
  useEffect(() => {
    preloadMatchedPages(ROUTE_OBJECTS, pathname);
  }, [pathname]);
  useEffect(() => prefetchWhenIdle(LIKELY_NEXT_PAGES), []);
  return (
    <Suspense fallback={<Spinner />}>
      <Routes>{ROUTES}</Routes>
    </Suspense>
  );
};

export default App;
