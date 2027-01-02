"""The content report route: a member tells support about an issue or a comment."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.common.api.dependencies.authz import AuthzContext, Capability, require
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.domains.discussion.content_reports import send_report
from app.domains.discussion.schemas.discussion import ContentReportCreate

router = APIRouter()


@router.post("/{workspace_id}/reports", status_code=status.HTTP_204_NO_CONTENT)
def report_content(
    payload: ContentReportCreate,
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ, allow_read_only_role=True))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> None:
    """Send a report of one issue or comment to support.

    Open to every signed-in member who can see the content, viewers and guests
    included, because it changes nothing in the workspace. Support receives a copy
    of the reported text as it is stored now, and who reported it. A 204 means the mail
    provider took the report; anything else means support did not get it.
    """
    send_report(repositories, context, payload)
