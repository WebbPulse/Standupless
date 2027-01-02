"""The teams stage of the team purge, the last: the tombstoned team row itself.

Repeats the delete route's own purges first, so a team deleted before a later
membership or label write landed leaves nothing behind, then removes the row.
Alert integration keys are revoked here and only then are the integration rows
removed, since the rows are what name the keys.
The private marker goes last of all, so the issues a private team held stay
hidden until every earlier stage has purged them.
The removal is conditional on the tombstone, so a replayed message is a no-op.

In a workspace purge the teams are not tombstoned: the workspace's purge mark is
the authority, so each team row is removed outright, and the whole-workspace step
then clears whatever the teams domain still holds for the tenant.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.common.alert_integrations import revoke_team_integration_keys
from app.common.api.dependencies.repositories import Repositories
from app.common.icons import delete_icon_objects, team_owner, workspace_teams_prefix
from app.common.team_purge import WORKSPACE, Deadline, PurgeJob
from app.common.team_purge import build_router as build_purge_router

STAGE = "teams"


def step(repositories: Repositories, job: PurgeJob, deadline: Deadline) -> int | None:
    """Purge the team's own rows and icon, then remove the tombstoned team."""
    workspace_id, team_id = job.workspace_id, job.team_id
    repositories.memberships.delete_team_memberships(workspace_id, team_id)
    revoke_team_integration_keys(repositories, workspace_id, team_id)
    repositories.team_config.delete_team_alert_integrations(workspace_id, team_id)
    repositories.alerts.delete_team_alerts(workspace_id, team_id)
    repositories.team_config.delete_for_team(workspace_id, team_id)
    repositories.counters.delete_for_team(workspace_id, team_id)
    repositories.teams.delete_aliases(workspace_id, team_id)
    delete_icon_objects(team_owner(workspace_id, team_id).prefix)
    if job.kind == WORKSPACE:
        repositories.teams.delete(workspace_id, team_id)
    else:
        repositories.teams.delete_tombstoned(workspace_id, team_id)
    repositories.memberships.set_team_private(workspace_id, team_id, False)
    return None


def workspace_step(repositories: Repositories, job: PurgeJob, deadline: Deadline) -> int | None:
    """Clear every teams-domain row and team icon the workspace still holds."""
    workspace_id = job.workspace_id
    delete_icon_objects(workspace_teams_prefix(workspace_id))
    repositories.team_config.delete_workspace_rows(workspace_id)
    repositories.alerts.delete_workspace_rows(workspace_id)
    repositories.counters.delete_workspace_rows(workspace_id)
    repositories.teams.delete_workspace_rows(workspace_id)
    return None


def build_router(repositories: Repositories | None = None) -> APIRouter:
    """This stage's consumer router."""
    return build_purge_router(STAGE, STAGE, step, repositories, workspace_step=workspace_step)
