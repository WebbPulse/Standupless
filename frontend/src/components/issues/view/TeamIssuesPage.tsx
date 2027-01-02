/**
 * One team's issues as a list or a board, resolved from the `:keyPrefix` in
 * the route. The list and the board are the same page opened with a
 * different layout, so a filter or grouping carried in the URL survives a
 * switch between the two tabs. The archive is the list again, reading only
 * the team's archived issues.
 *
 * A parent team's list and board roll up the issues of the sub-teams the
 * caller can see, as Linear does, with a toggle in the toolbar to show the
 * team's own issues alone. Turning the roll-up off is kept in the URL as
 * `subteams=0`, so a link to the narrower list stays narrow.
 *
 * The list and the board open over the team's default display when its
 * admins have set one, and over the built-in display otherwise. A team admin
 * keeps or clears that default from the display menu; the archive always
 * opens over the built-in list. The insights panel beside the list and the
 * board has a default for everyone of its own, one for both, kept from the
 * panel's settings menu.
 *
 * The list and the board open on one of three presets named in the URL's
 * `scope`: every issue, the active ones or the backlog. The filters and
 * display options apply on top of the preset, and each preset reopens in the
 * display the viewer last left it in. The list mounts only once that display
 * is in the URL, so it never reads for the URL it is about to leave.
 */

import type React from 'react';
import { useCallback, useMemo } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import { usePolledQuery } from '@webbpulse/api-client/react';
import { useParams, useSearchParams } from 'react-router-dom';
import {
  getDisplayDefaults,
  updateDisplayDefaults,
  type TeamDisplayDefaultsUpdate,
} from '../../../api/teams';
import { useScopeDisplayMemory } from '../../../hooks/useScopeDisplayMemory';
import { useSubTeamRollUp } from '../../../hooks/useSubTeamRollUp';
import { useReadState } from '../../../hooks/useReadState';
import { useTeam } from '../../../hooks/useTeam';
import { useTeamIssuesPrefetch } from '../../../hooks/useTeamIssuesPrefetch';
import { useWorkspace } from '../../../hooks/useWorkspace';
import { canWriteIssues, isTeamAdmin } from '../../../lib/capabilities';
import { errorMessage } from '../../../lib/errors';
import { isRetired } from '../../../lib/teamRetirement';
import type { ViewLayout } from '../../../api/views';
import {
  defaultViewState,
  parseViewState,
  type ViewState,
} from '../../../lib/issueView';
import { LOOKUP_POLL_MS } from '../../../lib/polling';
import { stateToTeamDisplay, teamDefaultState } from '../../../lib/teamDisplay';
import {
  parseTeamIssueScope,
  scopeDisplayKey,
  teamScopeCategories,
  teamScopeEmptyMessage,
  teamScopeFilters,
} from '../../../lib/teamIssueScope';
import RetiredTeamBanner from '../../team/RetiredTeamBanner';
import { ErrorAlert } from '../../ui/alert';
import EmptyState from '../../ui/empty-state';
import FavoriteButton from '../../ui/FavoriteButton';
import ReadGate from '../../ui/read-gate';
import { SkeletonRows, SkeletonToolbar } from '../../ui/skeleton';
import SubTeamToggle from '../../workspace/SubTeamToggle';
import TeamIssueScopeTabs from '../../workspace/TeamIssueScopeTabs';
import TeamTabs from '../../workspace/TeamTabs';
import TeamTitle from '../../workspace/TeamTitle';
import WorkspaceShell from '../../workspace/WorkspaceShell';
import type { InsightsDisplay } from '../../../types/Api';
import type { InsightsDefaultControl } from './InsightsPanel';
import IssueViewPage, { type TeamDefaultControl } from './IssueViewPage';
import { TeamDisplayDefaultsReadSchema } from '../../../api/schemas.generated';

/** The built-in display the archive opens over. */
const ARCHIVE_BASE = defaultViewState('list');

/** The field of a team's display defaults that holds one layout's page. */
const PAGE_FIELD = {
  list: 'list_display',
  board: 'board_display',
} as const satisfies Record<ViewLayout, keyof TeamDisplayDefaultsUpdate>;

/** Props for TeamIssuesPage. */
export interface TeamIssuesPageProps {
  layout: ViewLayout;
  /** True for the team's archive, which lists its archived issues alone. */
  archive?: boolean;
}

/** The team's issues in the given layout. */
export const TeamIssuesPage: React.FC<TeamIssuesPageProps> = ({
  layout,
  archive = false,
}) => {
  const { keyPrefix, slug = '' } = useParams<{
    keyPrefix: string;
    slug: string;
  }>();
  const { workspace } = useWorkspace();
  const { team, workspaceId, isLoading, notFound, error, refetch } =
    useTeam(keyPrefix);
  const teamRead = useReadState('teams', {
    hasData: !isLoading,
    error,
    refetch,
  });
  const { subTeams, rollUp, toggle } = useSubTeamRollUp(team, !archive);
  const teams = useMemo(
    () => (team === null ? [] : rollUp ? [team, ...subTeams] : [team]),
    [team, subTeams, rollUp]
  );
  const [params] = useSearchParams();
  const preset = archive ? 'all' : parseTeamIssueScope(params);
  const scope = useMemo(
    () =>
      team === null
        ? {}
        : {
            team_id: team.id,
            ...(archive ? { archived_only: true } : teamScopeFilters(preset)),
            ...(rollUp ? { include_sub_teams: true } : {}),
          },
    [team, archive, rollUp, preset]
  );
  const auth = useQueryAuth();
  const teamId = team?.id ?? '';
  const defaults = usePolledQuery(
    ({ signal }) => getDisplayDefaults(workspaceId, teamId, signal),
    {
      parse: TeamDisplayDefaultsReadSchema,
      intervalMs: LOOKUP_POLL_MS,
      enabled: workspaceId !== '' && teamId !== '' && !archive,
      queryKey: ['team-display-defaults', workspaceId, teamId],
      auth,
    }
  );
  const field = PAGE_FIELD[layout];
  const stored = defaults.data?.[field];
  const base = useMemo(
    () => teamDefaultState(layout, stored),
    [layout, stored]
  );
  const refetchDefaults = defaults.refetch;
  const writeDefault = useCallback(
    async (state: ViewState | null) => {
      await updateDisplayDefaults(workspaceId, teamId, {
        [field]: state === null ? null : stateToTeamDisplay(state),
      });
      await refetchDefaults();
    },
    [workspaceId, teamId, field, refetchDefaults]
  );
  const admin = team !== null && isTeamAdmin(workspace?.role, team.role);
  const teamDefault = useMemo<TeamDefaultControl | undefined>(
    () =>
      admin
        ? {
            isSet: stored !== null && stored !== undefined,
            save: (state) => writeDefault(state),
            clear: () => writeDefault(null),
          }
        : undefined,
    [admin, stored, writeDefault]
  );
  const insightsStored = defaults.data?.insights_display ?? null;
  const writeInsightsDefault = useCallback(
    async (display: InsightsDisplay | null) => {
      await updateDisplayDefaults(workspaceId, teamId, {
        insights_display: display,
      });
      await refetchDefaults();
    },
    [workspaceId, teamId, refetchDefaults]
  );
  const insightsDefault = useMemo<InsightsDefaultControl>(
    () => ({
      display: insightsStored,
      save: admin ? writeInsightsDefault : undefined,
    }),
    [insightsStored, admin, writeInsightsDefault]
  );
  const urlState = useMemo(
    () => parseViewState(params, teamDefaultState(layout, null)),
    [layout, params]
  );
  const loadingToolbar = (
    <SkeletonToolbar
      label="Loading toolbar"
      filterRow={urlState.filters.length + urlState.groups.length > 0}
    />
  );
  const defaultsReady = !(defaults.isLoading && defaults.data === null);
  const displayKey =
    team === null || archive
      ? undefined
      : scopeDisplayKey(team.id, layout, preset);
  const displaySettled = useScopeDisplayMemory(
    defaultsReady ? displayKey : undefined
  );
  const scopeKey =
    team === null
      ? ''
      : [
          'team',
          team.id,
          ...(rollUp ? ['sub-teams'] : []),
          ...(preset === 'all' ? [] : [preset]),
        ].join(':');
  const readSent = useTeamIssuesPrefetch(
    displayKey === undefined
      ? null
      : { workspaceId, scopeKey, scope, params, displayKey, base },
    defaultsReady
  );

  if (teamRead.status === 'ready' && (notFound || team === null)) {
    return (
      <WorkspaceShell title="Team not found">
        {error !== null && (
          <ErrorAlert
            message={errorMessage(error, 'Could not load this team.')}
          />
        )}
        <EmptyState message="No team in this workspace uses that key, or you do not have access to it." />
      </WorkspaceShell>
    );
  }

  if (team === null) {
    return (
      <WorkspaceShell toolbar={loadingToolbar} flush>
        <div className="px-4 py-3 lg:px-6">
          <ReadGate
            read={teamRead}
            placeholder={<SkeletonRows count={8} label="Loading team" />}
            errorMessage={errorMessage(error, 'Could not load this team.')}
          >
            {null}
          </ReadGate>
        </div>
      </WorkspaceShell>
    );
  }

  const writable =
    !isRetired(team) && canWriteIssues(workspace?.role, team.role);

  if (archive) {
    return (
      <IssueViewPage
        key={`${team.id}:archive`}
        workspaceId={workspaceId}
        slug={slug}
        title={
          <TeamTitle
            name={`${team.name} archived issues`}
            keyPrefix={team.key_prefix}
          />
        }
        scopeKey={`team-archive:${team.id}`}
        scope={scope}
        teams={teams}
        base={ARCHIVE_BASE}
        canEdit={writable}
        homeTeam={team}
        archive
        emptyMessage={`No archived issues in ${team.name}.`}
      />
    );
  }

  const titleAccessory = (
    <>
      <FavoriteButton
        workspaceId={workspaceId}
        kind="team"
        targetId={team.id}
        title={team.name}
        preview={{ team_key_prefix: team.key_prefix }}
      />
      <TeamIssueScopeTabs current={preset} />
    </>
  );

  if (!defaultsReady || !displaySettled || !readSent) {
    return (
      <WorkspaceShell
        title={<TeamTitle name={team.name} keyPrefix={team.key_prefix} />}
        titleAccessory={titleAccessory}
        toolbar={loadingToolbar}
        flush
      >
        <div className="px-4 py-3 lg:px-6">
          <SkeletonRows count={8} label="Loading team" />
        </div>
      </WorkspaceShell>
    );
  }

  return (
    <IssueViewPage
      key={team.id}
      workspaceId={workspaceId}
      slug={slug}
      title={<TeamTitle name={team.name} keyPrefix={team.key_prefix} />}
      titleAccessory={titleAccessory}
      tabs={
        <>
          <TeamTabs
            slug={slug}
            keyPrefix={team.key_prefix}
            teamId={team.id}
            current={layout === 'board' ? 'board' : 'issues'}
          />
          {subTeams.length > 0 && (
            <SubTeamToggle rollUp={rollUp} onToggle={toggle} />
          )}
        </>
      }
      scopeKey={scopeKey}
      scope={scope}
      teams={teams}
      base={base}
      teamDefault={teamDefault}
      insightsDefault={insightsDefault}
      canEdit={writable}
      homeTeam={team}
      emptyMessage={teamScopeEmptyMessage(preset, team.name)}
      statusCategories={teamScopeCategories(preset)}
      notice={
        isRetired(team) ? (
          <RetiredTeamBanner
            workspaceId={workspaceId}
            team={team}
            canUnretire={admin}
          />
        ) : undefined
      }
    />
  );
};

export default TeamIssuesPage;
