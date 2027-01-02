"""Every team's statuses, labels, members and cycles in one read, for pages that show several teams.

Each team's own routes answer these one list at a time, so a page over N teams
used to send four requests a team. This reads the whole workspace instead: one
teams query, then the workflow rows, the cycles and the team memberships side by
side, then the members' user and workspace rows in one batch each. The read count
is the same for one team or fifty. The workspace statuses and labels are answered
once, and each team only with how its lists differ from them.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import TypeVar

from webbpulse.dynamodb import gather_reads

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.schemas.planning import CycleRead
from app.common.api.schemas.team_config import (
    SharedTeamConfigListRead,
    SharedTeamConfigRead,
    TeamConfigListRead,
    TeamConfigRead,
)
from app.common.api.schemas.teams import LabelRead, StatusRead, TeamMemberRead
from app.common.cycle_writes import with_gaps
from app.common.db.dynamo.memberships import Membership
from app.common.db.dynamo.planning import Cycle
from app.common.db.dynamo.team_config import Label, Status, TeamWorkflow, WorkspaceWorkflows
from app.common.db.dynamo.teams import Team
from app.common.db.dynamo.users import User
from app.common.member_status import status_for
from app.common.planning_rules import team_counts_unestimated
from app.common.team_time import local_date

Row = TypeVar("Row", StatusRead, LabelRead)


def list_team_configs(
    repositories: Repositories, context: AuthzContext, share_workspace_rows: bool = False
) -> TeamConfigListRead | SharedTeamConfigListRead:
    """The config of every team the caller finds, each list as its own route would answer it.

    With `share_workspace_rows`, each team's statuses and labels are answered as
    how they differ from the workspace's, which are answered once, as
    `SharedTeamConfigRead` describes; without it, every team carries its full
    lists. The reads are the same either way. A team
    is listed when the caller finds it, so a workspace admin outside a private
    team still gets its statuses, labels and members, as the per-team routes
    give them, but not its cycles, which stay with its content.

    Args:
        repositories: The request's repository bundle.
        context: The caller's resolved authorization.
        share_workspace_rows: Whether to answer the workspace statuses and
            labels once rather than in every team.

    Returns:
        One entry per team in the workspace's team order, in the shape asked for.
    """
    workspace_id = context.workspace_id
    teams = [
        team for team in repositories.teams.list_for_workspace(workspace_id) if context.can_find_team(team.team_id)
    ]
    if not teams:
        if share_workspace_rows:
            return SharedTeamConfigListRead(workspace_statuses=[], workspace_labels=[], teams=[])
        return TeamConfigListRead(teams=[])
    team_ids = [team.team_id for team in teams]
    resolved: list[WorkspaceWorkflows] = []
    cycles: list[Cycle] = []
    memberships: list[Membership] = []
    gather_reads(
        [
            lambda: resolved.append(
                repositories.team_config.list_workspace_workflows(
                    workspace_id, team_ids, changed_only=share_workspace_rows
                )
            ),
            lambda: cycles.extend(repositories.planning.list_workspace_cycles(workspace_id)),
            lambda: memberships.extend(repositories.memberships.list_all_team_memberships(workspace_id)),
        ]
    )
    workflows = resolved[0]
    members_by_team = _members_by_team(memberships, set(team_ids))
    user_ids = list(dict.fromkeys(m.user_id for rows in members_by_team.values() for m in rows))
    users: dict[str, User] = {}
    workspace_rows: dict[str, Membership] = {}
    if user_ids:
        gather_reads(
            [
                lambda: users.update(repositories.users.get_many(user_ids)),
                lambda: workspace_rows.update(repositories.memberships.get_many(workspace_id, user_ids)),
            ]
        )
    cycles_by_team: dict[str, list[Cycle]] = defaultdict(list)
    for cycle in cycles:
        cycles_by_team[cycle.team_id].append(cycle)
    team_statuses = {team_id: _statuses(workflow) for team_id, workflow in workflows.teams.items()}
    team_labels = {team_id: _labels(workflow) for team_id, workflow in workflows.teams.items()}
    members = {
        team.team_id: [
            TeamMemberRead.from_rows(
                m, users.get(m.user_id), user_status=status_for(workspace_rows.get(m.user_id), None)
            )
            for m in members_by_team.get(team.team_id, [])
        ]
        for team in teams
    }
    team_cycles = {
        team.team_id: _cycles(team, cycles_by_team.get(team.team_id, [])) if context.can_see_team(team.team_id) else []
        for team in teams
    }
    if not share_workspace_rows:
        return TeamConfigListRead(
            teams=[
                TeamConfigRead(
                    team_id=team.team_id,
                    statuses=team_statuses.get(team.team_id, []),
                    labels=team_labels.get(team.team_id, []),
                    members=members[team.team_id],
                    cycles=team_cycles[team.team_id],
                )
                for team in teams
            ]
        )
    workspace_statuses = _statuses(workflows.workspace)
    workspace_labels = _labels(workflows.workspace)
    return SharedTeamConfigListRead(
        workspace_statuses=workspace_statuses,
        workspace_labels=workspace_labels,
        teams=[
            SharedTeamConfigRead(
                team_id=team.team_id,
                statuses=_differing(team_statuses.get(team.team_id, []), workspace_statuses),
                labels=_differing(team_labels.get(team.team_id, []), workspace_labels),
                hidden_status_ids=_hidden_ids(workflows.teams[team.team_id].statuses, workspace_statuses),
                hidden_label_ids=_hidden_ids(workflows.teams[team.team_id].labels, workspace_labels),
                members=members[team.team_id],
                cycles=team_cycles[team.team_id],
            )
            for team in teams
        ],
    )


def _members_by_team(memberships: list[Membership], team_ids: set[str]) -> dict[str, list[Membership]]:
    """The listed teams' memberships grouped by team, each team's oldest first as its member route orders them."""
    grouped: dict[str, list[Membership]] = defaultdict(list)
    for membership in memberships:
        if membership.team_id in team_ids:
            grouped[membership.team_id].append(membership)
    return {team_id: sorted(rows, key=lambda row: row.joined_at) for team_id, rows in grouped.items()}


def _statuses(workflow: TeamWorkflow | None) -> list[StatusRead]:
    """A team's shown statuses in the order its statuses route answers them."""
    if workflow is None:
        return []
    shown = [row for row in workflow.statuses if not row.hidden]
    return [StatusRead.from_row(row) for row in sorted(shown, key=lambda row: (row.position, row.name))]


def _labels(workflow: TeamWorkflow | None) -> list[LabelRead]:
    """A team's shown labels in the order its labels route answers them."""
    if workflow is None:
        return []
    shown = [row for row in workflow.labels if not row.hidden]
    return [LabelRead.from_row(row) for row in sorted(shown, key=lambda row: row.name.lower())]


def _differing(rows: Sequence[Row], workspace: Sequence[Row]) -> list[Row]:
    """A team's shown rows that the workspace list does not already answer as they are, in the team's order."""
    shared = {row.id: row for row in workspace}
    return [row for row in rows if shared.get(row.id) != row]


def _hidden_ids(rows: Sequence[Status] | Sequence[Label], workspace: Sequence[Row]) -> list[str]:
    """The ids of the workspace rows a team hides, in the workspace list's order."""
    hidden = {row.status_id if isinstance(row, Status) else row.label_id for row in rows if row.hidden}
    return [row.id for row in workspace if row.id in hidden]


def _cycles(team: Team, chain: list[Cycle]) -> list[CycleRead]:
    """A team's cycles by start date, each with its status as of the team's today and its gap before it."""
    today = local_date(team.timezone).isoformat()
    counted = team_counts_unestimated(team)
    ordered = sorted(chain, key=lambda row: (row.start_date, row.cycle_id))
    return with_gaps([CycleRead.from_row(row, today, count_unestimated=counted) for row in ordered], chain)
