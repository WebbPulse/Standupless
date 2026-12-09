"""Alert integration and alert routes: a team's alert sources, their keys, and the alerts they raised.

Any team member may keep the team's integrations, and only a signed-in person may
mint, rotate or revoke an integration's key. The key's plaintext is in the create and
rotate responses and nowhere else.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status

from app.common import alert_integrations
from app.common.api.dependencies.authz import AuthzContext, Capability, require
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.api.schemas.alerts import (
    AlertListRead,
    AlertRead,
    IntegrationCreate,
    IntegrationListRead,
    IntegrationRead,
    IntegrationUpdate,
    IntegrationWithSecret,
)
from app.common.issue_rules import not_found, require_team_reader

router = APIRouter()

INTEGRATIONS = "/{workspace_id}/teams/{team_id}/alert-integrations"
ONE_INTEGRATION = f"{INTEGRATIONS}/{{integration_id}}"
ALERTS = "/{workspace_id}/teams/{team_id}/alerts"


@router.get(INTEGRATIONS, response_model=IntegrationListRead)
def list_alert_integrations(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> IntegrationListRead:
    """Every alert integration of the team, oldest first."""
    rows = alert_integrations.list_integrations(repositories, context, str(context.team_id))
    return IntegrationListRead(integrations=[IntegrationRead.from_row(row) for row in rows])


@router.post(INTEGRATIONS, response_model=IntegrationWithSecret, status_code=status.HTTP_201_CREATED)
def create_alert_integration(
    payload: IntegrationCreate,
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> IntegrationWithSecret:
    """Create an alert integration and show its key, the only time the key is ever shown."""
    row, secret = alert_integrations.create_integration(repositories, context, str(context.team_id), payload)
    return IntegrationWithSecret(**IntegrationRead.from_row(row).model_dump(), secret=secret)


@router.get(ONE_INTEGRATION, response_model=IntegrationRead)
def read_alert_integration(
    integration_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> IntegrationRead:
    """One alert integration of the team."""
    row = alert_integrations.get_integration(repositories, context, str(context.team_id), integration_id)
    return IntegrationRead.from_row(row)


@router.patch(ONE_INTEGRATION, response_model=IntegrationRead)
def update_alert_integration(
    payload: IntegrationUpdate,
    integration_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> IntegrationRead:
    """Change an integration's name, default policy or severity routes."""
    row = alert_integrations.update_integration(repositories, context, str(context.team_id), integration_id, payload)
    return IntegrationRead.from_row(row)


@router.post(f"{ONE_INTEGRATION}/rotate-key", response_model=IntegrationWithSecret)
def rotate_alert_integration_key(
    integration_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> IntegrationWithSecret:
    """Mint a new key for the integration, revoke the old one, and show the new one once."""
    row, secret = alert_integrations.rotate_key(repositories, context, str(context.team_id), integration_id)
    return IntegrationWithSecret(**IntegrationRead.from_row(row).model_dump(), secret=secret)


@router.delete(ONE_INTEGRATION, status_code=status.HTTP_204_NO_CONTENT)
def delete_alert_integration(
    integration_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> Response:
    """Delete an integration and revoke its key. The alerts it raised stay."""
    alert_integrations.delete_integration(repositories, context, str(context.team_id), integration_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(ALERTS, response_model=AlertListRead)
def list_alerts(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> AlertListRead:
    """The team's alerts, newest first."""
    team_id = str(context.team_id)
    require_team_reader(repositories, context, team_id)
    rows = repositories.alerts.list_alerts(context.workspace_id, team_id, limit=limit)
    return AlertListRead(alerts=[AlertRead.from_row(row) for row in rows])


@router.get(f"{ALERTS}/{{alert_id}}", response_model=AlertRead)
def read_alert(
    alert_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> AlertRead:
    """One alert of the team, with its escalation run."""
    team_id = str(context.team_id)
    require_team_reader(repositories, context, team_id)
    row = repositories.alerts.get_alert(context.workspace_id, team_id, alert_id)
    if row is None:
        raise not_found()
    return AlertRead.from_row(row)
