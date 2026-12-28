/**
 * The workspace home: what the signed in person should look at first, read in
 * one request that starts beside the team list rather than after it. A
 * greeting carries the day in plain numbers; the main column holds their open
 * work, grouped by what needs attention, what is started and what is next,
 * then the open pull requests on that work; the side column holds the pull
 * requests waiting on their review and the newest unread notifications.
 * Team and workspace wide views, such as what shipped, cycles and projects,
 * live on their own pages, so the home's read never grows with the workspace.
 * The review requests are the sidebar's own Reviews read, so they cost no
 * request of their own.
 *
 * The focus rows are the issue list's own rows, so an editor changes the
 * priority, status, labels, estimate, due date or assignee in place, written
 * optimistically over the home read until the next poll catches up.
 *
 * The rows draw as soon as the home read answers, without waiting on the
 * team config behind their statuses, labels and people, which fill in where
 * the rows already stand once it lands.
 *
 * The whole page is one keyboard list: j and k move row by row across every
 * section, Shift+J and Shift+K jump between sections and Enter opens the row.
 * The last read is kept in memory, so a return visit draws at once.
 *
 * A workspace with no team yet, or an admin's workspace still missing people
 * or GitHub, shows the setup steps instead of empty panels.
 */

import React, { useCallback, useMemo, useState } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import { usePolledQuery } from '@webbpulse/api-client/react';
import { LuCircleCheck, LuPlus } from 'react-icons/lu';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { browserTimezone, getHome } from '../../api/home';
import { readInstallation } from '../../api/integrations';
import {
  IssueViewEnvContext,
  type IssueViewEnv,
} from '../../components/issues/view/IssueViewContext';
import { IssueListRow } from '../../components/issues/view/ListRows';
import { Kbd } from '../../components/ui/badge';
import Button from '../../components/ui/button';
import EmptyState from '../../components/ui/empty-state';
import { LoadError } from '../../components/ui/load-error';
import ReadGate from '../../components/ui/read-gate';
import { SkeletonRows } from '../../components/ui/skeleton';
import WorkspaceShell from '../../components/workspace/WorkspaceShell';
import { useAuth } from '../../hooks/useAuth';
import { useCreateIssue } from '../../hooks/useCreateIssue';
import { useCreateTeam } from '../../hooks/useCreateTeam';
import { useIssueContext } from '../../hooks/useIssueContext';
import { useProjectChoices } from '../../hooks/useProjectLookup';
import { useReadState } from '../../hooks/useReadState';
import { useListKeyboardNav } from '../../hooks/useListKeyboardNav';
import { useOptimisticIssues } from '../../hooks/useOptimisticIssues';
import { useShortcut } from '../../hooks/useShortcuts';
import { useReviews } from '../../hooks/useSidebarData';
import { useTeams } from '../../hooks/useTeams';
import { useWorkspace } from '../../hooks/useWorkspace';
import { useWorkspaceMembers } from '../../hooks/useWorkspaceMembers';
import { canInviteMembers, canWriteIssues } from '../../lib/capabilities';
import { errorMessage } from '../../lib/errors';
import { defaultViewState, type ViewState } from '../../lib/issueView';
import {
  inboxPath,
  issuePath,
  myIssuesPath,
  reviewsPath,
  settingsPath,
} from '../../lib/paths';
import { installationKey } from '../../lib/queryKeys';
import { estimateOptionsOf } from '../../lib/validation';
import type { HomeRead, ReviewItemRead } from '../../types/Api';
import {
  GroupHeading,
  HomeSection,
  InboxRow,
  KeyHints,
  PullRequestRow,
  ReviewRow,
  SectionLink,
  SectionNote,
  SetupChecklist,
  type SetupStep,
} from './home/HomeParts';
import { cachedHome, rememberHome } from './home/homeCache';
import {
  contextTeamIds,
  focusGroups,
  greetingFor,
  jumpSection,
  navItems,
  pullRequestId,
  reviewId,
  reviewRequests,
  sectionStarts,
  type HomeNavItem,
} from './home/homeModel';
import { HomeReadSchema } from '../../api/schemas.generated';
import { InstallationStateSchema } from '../../api/derivedSchemas';

/** How often the home re-reads. */
const POLL_MS = 30000;

/** How often an admin's GitHub connection is re-read for the setup steps. */
const INSTALL_POLL_MS = 300000;

/** What a focus row shows: the issue list's row, trimmed to the home's width. */
const FOCUS_ROW_STATE: ViewState = {
  ...defaultViewState(),
  visible: [
    'priority',
    'id',
    'status',
    'sub_issues',
    'labels',
    'estimate',
    'due_date',
    'assignee',
  ],
};

/** The focus rows select nothing. */
const NO_SELECTION: ReadonlySet<string> = new Set();

/** The fewest characters the focus rows' key column is sized for. */
const MIN_KEY_CH = 6;

/** The setup steps for a workspace, done or not. */
const setupSteps = ({
  slug,
  hasTeams,
  memberCount,
  github,
  canCreateTeam,
  canInvite,
  onCreateTeam,
}: {
  slug: string;
  hasTeams: boolean;
  memberCount: number;
  github: 'installed' | 'not_installed' | 'not_configured' | null;
  canCreateTeam: boolean;
  canInvite: boolean;
  onCreateTeam: () => void;
}): SetupStep[] => {
  const steps: SetupStep[] = [
    {
      id: 'team',
      icon: 'team',
      title: 'Create a team',
      detail: 'Issues, cycles and projects all live in a team.',
      done: hasTeams,
      action: canCreateTeam ? (
        <Button variant="primary" size="sm" onClick={onCreateTeam}>
          <LuPlus className="h-3.5 w-3.5" aria-hidden="true" />
          Create a team
        </Button>
      ) : null,
    },
    {
      id: 'invite',
      icon: 'invite',
      title: 'Invite your people',
      detail: 'Bring in the software engineers you plan and ship with.',
      done: memberCount > 1,
      action: canInvite ? (
        <Link
          to={settingsPath(slug)}
          className="shrink-0 text-xs text-accent hover:underline"
        >
          Invite people
        </Link>
      ) : null,
    },
  ];
  if (github !== 'not_configured') {
    steps.push({
      id: 'github',
      icon: 'github',
      title: 'Connect GitHub',
      detail: 'Link pull requests to issues and move them as code ships.',
      done: github === 'installed',
      action: (
        <Link
          to={settingsPath(slug)}
          className="shrink-0 text-xs text-accent hover:underline"
        >
          Connect GitHub
        </Link>
      ),
    });
  }
  return steps;
};

/** The home page of one workspace. */
const WorkspaceHome: React.FC = () => {
  const { slug = '' } = useParams<{ slug: string }>();
  const navigate = useNavigate();
  const auth = useQueryAuth();
  const { user } = useAuth();
  const { workspace } = useWorkspace();
  const createTeam = useCreateTeam();
  const createIssue = useCreateIssue();
  const workspaceId = workspace?.id ?? '';
  const userId = user?.id ?? '';
  const isAdmin = workspace?.role === 'owner' || workspace?.role === 'admin';
  const canInvite = workspace !== null && canInviteMembers(workspace);
  const [timezone] = useState(browserTimezone);
  const [hour] = useState(() => new Date().getHours());

  const {
    data: teams,
    isLoading: teamsLoading,
    error: teamsError,
    refetch: refetchTeams,
  } = useTeams();
  const teamsRead = useReadState('teams', {
    hasData: teams !== null,
    error: teamsError,
    refetch: refetchTeams,
  });
  const hasTeams = teams !== null && teams.length > 0;
  const enabled = workspaceId !== '';

  const fetchHome = useCallback(
    async ({ signal }: { signal: AbortSignal }): Promise<HomeRead> => {
      const fresh = await getHome(workspaceId, timezone, signal);
      rememberHome(userId, workspaceId, fresh);
      return fresh;
    },
    [workspaceId, timezone, userId]
  );
  const homeKey = useMemo(
    () => ['home', workspaceId, timezone],
    [workspaceId, timezone]
  );
  const homeQuery = usePolledQuery(fetchHome, {
    parse: HomeReadSchema,
    intervalMs: POLL_MS,
    enabled,
    queryKey: homeKey,
    auth,
  });
  const home = homeQuery.data ?? cachedHome(userId, workspaceId);
  const homeRead = useReadState('home', {
    hasData: home !== null,
    error: homeQuery.error,
    refetch: homeQuery.refetch,
  });

  const members = useWorkspaceMembers(
    workspaceId,
    workspaceId !== '' && isAdmin
  );
  const installation = usePolledQuery(
    ({ signal }) => readInstallation(workspaceId, signal),
    {
      parse: InstallationStateSchema,
      intervalMs: INSTALL_POLL_MS,
      enabled: workspaceId !== '' && isAdmin,
      queryKey: installationKey(workspaceId),
      auth,
    }
  );
  const github = installation.data?.status ?? null;
  const reviewsRead = useReviews(workspaceId);
  const reviews = useMemo(() => reviewRequests(reviewsRead), [reviewsRead]);

  const groups = useMemo(
    () => (home === null ? [] : focusGroups(home.focus)),
    [home]
  );
  const items: HomeNavItem[] = useMemo(
    () => (home === null ? [] : navItems(home, groups, reviews)),
    [home, groups, reviews]
  );
  const starts = useMemo(() => sectionStarts(items), [items]);

  const teamById = useMemo(
    () => new Map((teams ?? []).map((team) => [team.id, team])),
    [teams]
  );

  const issueTeamIds = useMemo(
    () => [
      ...new Set(
        groups.flatMap((group) => group.issues.map((issue) => issue.team_id))
      ),
    ],
    [groups]
  );
  const contextTeams = useMemo(
    () => contextTeamIds(teams ?? [], issueTeamIds),
    [teams, issueTeamIds]
  );
  const {
    context,
    forTeam,
    createLabel,
    read: contextRead,
  } = useIssueContext(workspaceId, contextTeams, user?.id);

  const focusRead = useMemo(
    () => groups.flatMap((group) => group.issues),
    [groups]
  );
  const focusProjectIds = useMemo(
    () => focusRead.map((row) => row.project_id),
    [focusRead]
  );
  const focusContext = useProjectChoices(context, true, '', focusProjectIds);
  const focusWrites = useOptimisticIssues(workspaceId, focusRead, homeKey);
  const focusById = useMemo(
    () => new Map(focusWrites.issues.map((row) => [row.id, row])),
    [focusWrites.issues]
  );
  const keyCh = useMemo(
    () =>
      focusRead.reduce(
        (wide, row) => Math.max(wide, row.key.length),
        MIN_KEY_CH
      ),
    [focusRead]
  );

  const reviewHref = useCallback(
    (item: ReviewItemRead): string => {
      const issue = item.issues[0];
      return issue === undefined
        ? reviewsPath(slug)
        : issuePath(slug, issue.key);
    },
    [slug]
  );

  const hrefFor = useCallback(
    (item: HomeNavItem): string | null => {
      if (home === null) return null;
      switch (item.section) {
        case 'focus': {
          const issue = groups
            .flatMap((group) => group.issues)
            .find((row) => row.id === item.id);
          return issue === undefined ? null : issuePath(slug, issue.key);
        }
        case 'pull_requests': {
          const pr = home.pull_requests.find(
            (row) => pullRequestId(row) === item.id
          );
          return pr === undefined ? null : issuePath(slug, pr.issue.key);
        }
        case 'reviews': {
          const review = reviews.find((row) => reviewId(row) === item.id);
          return review === undefined ? null : reviewHref(review);
        }
        case 'inbox':
          return inboxPath(slug);
      }
    },
    [home, groups, slug, reviews, reviewHref]
  );

  const { activeIndex, setActiveIndex, registerItem } = useListKeyboardNav({
    count: items.length,
    resetKey: items.map((item) => item.id).join(','),
    onActivate: (index) => {
      const item = items[index];
      const href = item === undefined ? null : hrefFor(item);
      if (href !== null) void navigate(href);
    },
  });

  useShortcut({
    keys: 'shift+j',
    label: 'Next section',
    scope: 'page',
    group: 'Home',
    enabled: items.length > 0,
    handler: () => {
      setActiveIndex(jumpSection(items, activeIndex, 1));
    },
  });
  useShortcut({
    keys: 'shift+k',
    label: 'Previous section',
    scope: 'page',
    group: 'Home',
    enabled: items.length > 0,
    handler: () => {
      setActiveIndex(jumpSection(items, activeIndex, -1));
    },
  });

  const activeItem = items[activeIndex];
  const focusedId = activeItem?.section === 'focus' ? activeItem.id : null;
  const canEditFocus = issueTeamIds.some((teamId) =>
    canWriteIssues(workspace?.role, teamById.get(teamId)?.role)
  );
  const focusRow = useCallback(
    (id: string) => {
      const index = items.findIndex(
        (item) => item.section === 'focus' && item.id === id
      );
      if (index >= 0) setActiveIndex(index);
    },
    [items, setActiveIndex]
  );
  const focusEnv = useMemo<IssueViewEnv>(
    () => ({
      slug,
      state: FOCUS_ROW_STATE,
      context: focusContext,
      forTeam,
      scaleFor: (teamId) => teamById.get(teamId)?.estimate_scale ?? 'off',
      estimateOptionsFor: (teamId) => estimateOptionsOf(teamById.get(teamId)),
      teamNameFor: (teamId) => teamById.get(teamId)?.name,
      canEdit: canEditFocus,
      update: focusWrites.update,
      createLabel,
      focusedId,
      selected: NO_SELECTION,
      selectable: false,
      peekedKey: null,
      focus: focusRow,
      toggleSelected: () => undefined,
      peek: (row) => {
        void navigate(issuePath(slug, row.key));
      },
    }),
    [
      slug,
      focusContext,
      forTeam,
      teamById,
      canEditFocus,
      focusWrites.update,
      createLabel,
      focusedId,
      focusRow,
      navigate,
    ]
  );

  const rowProps = (index: number) => ({
    isActive: activeIndex === index,
    rowRef: registerItem(index),
    onPointerEnter: () => {
      setActiveIndex(index);
    },
  });

  const openCreateTeam = () => {
    createTeam.open();
  };

  if (teamsLoading || teams === null) {
    return (
      <WorkspaceShell title="Home">
        <ReadGate
          read={teamsRead}
          placeholder={<SkeletonRows label="Loading your workspace" />}
          errorMessage={errorMessage(teamsError, 'Could not load your teams.')}
        >
          {null}
        </ReadGate>
      </WorkspaceShell>
    );
  }

  if (!hasTeams) {
    return (
      <WorkspaceShell title="Home">
        <div className="mx-auto max-w-xl space-y-4 pt-10">
          {createTeam.canCreate ? (
            <>
              <div className="space-y-1">
                <p className="text-lg font-semibold tracking-tight text-text">
                  Welcome to {workspace?.name ?? 'your workspace'}
                </p>
                <p className="text-sm text-text-muted">
                  Three steps and the home fills with your team&apos;s work.
                </p>
              </div>
              <SetupChecklist
                steps={setupSteps({
                  slug,
                  hasTeams,
                  memberCount: members.length,
                  github: isAdmin ? github : 'not_configured',
                  canCreateTeam: true,
                  canInvite,
                  onCreateTeam: openCreateTeam,
                })}
              />
            </>
          ) : (
            <EmptyState message="You are not on a team in this workspace yet. Ask a workspace admin to add you to one." />
          )}
        </div>
      </WorkspaceShell>
    );
  }

  const firstName = (user?.display_name ?? '').trim().split(/\s+/)[0] ?? '';
  const greeting = greetingFor(hour);

  const showSetup =
    isAdmin &&
    members.length > 0 &&
    (members.length === 1 || github === 'not_installed');

  const createIssueAction = createIssue.canCreate ? (
    <Button
      variant="primary"
      size="sm"
      onClick={() => {
        createIssue.open();
      }}
    >
      <LuPlus className="h-3.5 w-3.5" aria-hidden="true" />
      New issue
    </Button>
  ) : undefined;

  function renderSummary(data: HomeRead): React.ReactNode {
    const focus = data.focus;
    const open = data.focus.truncated
      ? `${String(focus.open_count)}+`
      : String(focus.open_count);
    const parts: { id: string; node: React.ReactNode }[] = [
      {
        id: 'open',
        node: (
          <Link to={myIssuesPath(slug)} className="hover:text-text">
            {open} open
          </Link>
        ),
      },
    ];
    if (focus.attention_count > 0) {
      parts.push({
        id: 'attention',
        node: (
          <span className="text-warning">
            {String(focus.attention_count)} need attention
          </span>
        ),
      });
    }
    parts.push(
      {
        id: 'progress',
        node: <span>{String(focus.in_progress_count)} in progress</span>,
      },
      {
        id: 'inbox',
        node: (
          <Link to={inboxPath(slug)} className="hover:text-text">
            {String(data.inbox.unread_count)} unread
          </Link>
        ),
      }
    );
    return (
      <p className="flex flex-wrap items-center gap-x-2 text-sm text-text-muted tabular-nums">
        {parts.map((part, index) => (
          <React.Fragment key={part.id}>
            {index > 0 && (
              <span aria-hidden="true" className="text-text-faint">
                ·
              </span>
            )}
            {part.node}
          </React.Fragment>
        ))}
      </p>
    );
  }

  function renderBody(data: HomeRead): React.ReactNode {
    const focusStart = starts.get('focus') ?? 0;
    const pullRequestsStart = starts.get('pull_requests') ?? 0;
    const reviewsStart = starts.get('reviews') ?? 0;
    const inboxStart = starts.get('inbox') ?? 0;
    let focusIndex = focusStart;

    return (
      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_340px] 2xl:grid-cols-[minmax(0,1fr)_420px]">
        <div className="min-w-0 space-y-5">
          <HomeSection
            id="home-focus"
            title="Your focus"
            count={
              data.focus.truncated
                ? `${String(data.focus.open_count)}+`
                : String(data.focus.open_count)
            }
            action={
              <SectionLink to={myIssuesPath(slug)}>My issues</SectionLink>
            }
          >
            {groups.length === 0 ? (
              <EmptyState
                className="py-8"
                icon={<LuCircleCheck />}
                message="Nothing open is assigned to you. Pick something up, or file a new issue."
                action={
                  createIssue.canCreate ? (
                    <span className="flex items-center gap-2 text-xs text-text-faint">
                      Press <Kbd>C</Kbd> to create an issue
                    </span>
                  ) : undefined
                }
              />
            ) : (
              <IssueViewEnvContext.Provider value={focusEnv}>
                <ul
                  aria-label="Your open issues"
                  className="-mb-px"
                  style={
                    { '--issue-key-ch': String(keyCh) } as React.CSSProperties
                  }
                >
                  {groups.map((group) => (
                    <React.Fragment key={group.id}>
                      <GroupHeading
                        label={group.label}
                        total={group.total}
                        tone={group.tone}
                      />
                      {group.issues.map((issue) => {
                        const index = focusIndex++;
                        return (
                          <IssueListRow
                            key={issue.id}
                            issue={focusById.get(issue.id) ?? issue}
                            rowRef={registerItem(index)}
                          />
                        );
                      })}
                    </React.Fragment>
                  ))}
                </ul>
              </IssueViewEnvContext.Provider>
            )}
          </HomeSection>

          {data.pull_requests.length > 0 && (
            <HomeSection
              id="home-pull-requests"
              title="Your pull requests"
              count={String(data.pull_requests.length)}
            >
              <ul aria-label="Your open pull requests">
                {data.pull_requests.map((item, offset) => (
                  <PullRequestRow
                    key={pullRequestId(item)}
                    item={item}
                    href={issuePath(slug, item.issue.key)}
                    {...rowProps(pullRequestsStart + offset)}
                  />
                ))}
              </ul>
            </HomeSection>
          )}
        </div>

        <aside className="min-w-0 space-y-5" aria-label="Waiting on you">
          {showSetup && (
            <SetupChecklist
              steps={setupSteps({
                slug,
                hasTeams,
                memberCount: members.length,
                github,
                canCreateTeam: createTeam.canCreate,
                canInvite,
                onCreateTeam: openCreateTeam,
              })}
            />
          )}

          {reviews.length > 0 && (
            <HomeSection
              id="home-reviews"
              title="Review requests"
              count={String(reviewsRead?.counts.needs_review ?? reviews.length)}
              action={
                <SectionLink to={reviewsPath(slug)}>All reviews</SectionLink>
              }
            >
              <ul aria-label="Pull requests waiting on your review">
                {reviews.map((item, offset) => (
                  <ReviewRow
                    key={reviewId(item)}
                    item={item}
                    href={reviewHref(item)}
                    {...rowProps(reviewsStart + offset)}
                  />
                ))}
              </ul>
            </HomeSection>
          )}

          <HomeSection
            id="home-inbox"
            title="Inbox"
            count={`${String(data.inbox.unread_count)} unread`}
            action={<SectionLink to={inboxPath(slug)}>Open inbox</SectionLink>}
          >
            {data.inbox.items.length === 0 ? (
              <SectionNote>You are all caught up.</SectionNote>
            ) : (
              <ul aria-label="Unread notifications">
                {data.inbox.items.map((item, offset) => (
                  <InboxRow
                    key={item.notification_id}
                    item={item}
                    href={inboxPath(slug)}
                    {...rowProps(inboxStart + offset)}
                  />
                ))}
              </ul>
            )}
          </HomeSection>
        </aside>
      </div>
    );
  }

  const body =
    home === null || homeRead.status !== 'ready' ? (
      <ReadGate
        read={homeRead}
        placeholder={<SkeletonRows count={8} label="Loading your home" />}
        errorMessage={errorMessage(
          homeQuery.error,
          'Could not load your home.'
        )}
      >
        {null}
      </ReadGate>
    ) : (
      <>
        {contextRead.status === 'error' && (
          <LoadError
            message="Couldn't load the statuses, labels and members of your teams."
            onRetry={contextRead.retry}
          />
        )}
        {renderBody(home)}
      </>
    );

  return (
    <WorkspaceShell title="Home" actions={createIssueAction}>
      <div className="mx-auto max-w-[1680px] space-y-5">
        <header className="space-y-1">
          <p className="text-lg font-semibold tracking-tight text-text">
            {firstName === '' ? greeting : `${greeting}, ${firstName}`}
          </p>
          {home === null ? (
            <p className="text-sm text-text-muted">
              Here is the day in {workspace?.name ?? 'this workspace'}.
            </p>
          ) : (
            renderSummary(home)
          )}
        </header>
        {body}
        {home !== null && items.length > 0 && <KeyHints />}
      </div>
    </WorkspaceShell>
  );
};

export default WorkspaceHome;
