"""The workspace route that answers every visible team's statuses, labels, members and cycles at once."""

from __future__ import annotations

from typing import Annotated, Union

from fastapi import APIRouter, Depends, Query, Request, Response

from app.common.api.conditional import conditional_model_response
from app.common.api.dependencies.authz import AuthzContext, Capability, require
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.api.schemas.team_config import SharedTeamConfigListRead, TeamConfigListRead
from app.common.team_configs import list_team_configs

router = APIRouter()


@router.get(
    "/{workspace_id}/teams/config",
    response_model=Union[SharedTeamConfigListRead, TeamConfigListRead],
)
def list_team_config(
    request: Request,
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    share_workspace_rows: Annotated[bool, Query()] = False,
) -> Response:
    """Every team the caller finds, with its statuses, labels, members and cycles, in one answer.

    A page over several teams reads this once rather than four routes a team. The
    reads behind it do not grow with the team count. With `share_workspace_rows`
    the workspace statuses and labels are answered once rather than in every
    team, which keeps a workspace of many teams under Lambda's response size
    limit; without it, the deprecated full body is answered, for clients built
    before that shape. The answer carries a weak
    `ETag`, so an unchanged poll gets a 304. The body is encoded once by
    pydantic-core, since a workspace of many teams answers tens of thousands of
    labels and FastAPI's encoder walk over them cost seconds. The path sits under the teams
    prefix the gateway already routes to this function, and the router is
    registered ahead of the one serving `/teams/{team_id}`, which a ULID team id
    can never read as `config`.

    Args:
        request: The incoming request, for its `If-None-Match`.
        context: The caller's resolved authorization.
        repositories: The request's repository bundle.
        share_workspace_rows: Whether to answer the `SharedTeamConfigListRead`
            shape rather than the deprecated full `TeamConfigListRead`.

    Returns:
        The body in the shape asked for, or a 304 when it is unchanged.
    """
    return conditional_model_response(request, list_team_configs(repositories, context, share_workspace_rows))
