"""The workspace sync routes a local store bootstraps from.

`GET /sync/reference` answers the reference data in one body with a weak ETag,
`GET /sync/issues` pages one team's issues by phase, and `POST /sync/changes`
answers what changed in each team since the client's cursors. All three are
narrowed to the caller's workspace and the teams they may read, as the shared
modules describe.
"""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query, Request, Response
from webbpulse.http import conditional_response

from app.common.api.dependencies.authz import AuthzContext, Capability, require
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.api.schemas.sync import (
    SyncChangesRead,
    SyncChangesRequest,
    SyncIssuePageRead,
    SyncPhase,
    SyncReferenceRead,
)
from app.common.workspace_changes import sync_changes
from app.common.workspace_sync import sync_issue_page, sync_reference

router = APIRouter()


@router.get("/{workspace_id}/sync/reference", response_model=SyncReferenceRead)
def read_sync_reference(
    request: Request,
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> Response:
    """The teams, statuses, labels, projects, milestones, cycles and members the caller may read.

    Args:
        request: The request, whose `If-None-Match` turns an unchanged answer into a 304.
        context: The caller, resolved against the workspace in the path.
        repositories: The request's repository bundle.

    Returns:
        The reference body with its weak ETag, or a 304 when the caller's tag still matches.
    """
    body = sync_reference(repositories, context)
    return conditional_response(request, body, etag=body.etag)


@router.get("/{workspace_id}/sync/issues", response_model=SyncIssuePageRead)
def read_sync_issues(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    team_id: Annotated[str, Query(min_length=1)],
    phase: Annotated[SyncPhase, Query()] = "active",
    cursor: Annotated[Optional[str], Query()] = None,
) -> SyncIssuePageRead:
    """One page of one team's issues, without descriptions, for a local store's bootstrap.

    Args:
        context: The caller, resolved against the workspace in the path.
        repositories: The request's repository bundle.
        team_id: The team to read; one the caller cannot read is a 404.
        phase: `active` for triage and open work, `closed` for completed and cancelled work.
        cursor: The previous page's `next_cursor`.

    Returns:
        The page, its next cursor, and on the last page the team's change feed cursor.
    """
    return sync_issue_page(repositories, context, team_id, phase, cursor)


@router.post("/{workspace_id}/sync/changes", response_model=SyncChangesRead)
def pull_sync_changes(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    body: SyncChangesRequest,
) -> SyncChangesRead:
    """What changed in each of the caller's teams since the cursors the client holds.

    A read sent as a POST because the cursor map does not fit a query string. A
    suspended or removed member is refused with 404 before anything is read.

    Args:
        context: The caller, resolved against the workspace in the path.
        repositories: The request's repository bundle.
        body: The cursor per team and the reference tag the client holds.

    Returns:
        Each readable team's changes and next cursor, the team set diff, and the reference when it moved.
    """
    return sync_changes(repositories, context, body)
