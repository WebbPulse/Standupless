"""The pull requests linked to one issue, read by anyone who can read the issue.

Linking is decided by the consumer, so the one write here is the unlink a team
member makes when a pull request named the wrong issue. A merged or
closed pull request still showing running checks queues one read of them back
from GitHub, which is how a row whose last check result was lost repairs itself. The read is
the `ws_issue-link-index` query, which is why the link row carries the workspace
and issue in one attribute rather than being found by scanning the partition.
"""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Path, Query
from webbpulse.dynamodb import encode_start_key
from webbpulse.http import CursorPage

from app.common.api.dependencies.authz import AuthzContext, Capability, require
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.api.pagination import resume_key
from app.common.db.dynamo.github import IssueLink
from app.common.issue_keys import current
from app.common.issue_privacy import can_see_issue
from app.domains.integrations import pr_status
from app.domains.integrations.pr_unlink import unlink_pull_request, unlinked_read
from app.domains.integrations.schemas.integrations import (
    IssueLinkRead,
    PullRequestUnlinkCreate,
    PullRequestUnlinkRead,
)
from app.domains.integrations.service import link_reads, not_found

router = APIRouter()

DEFAULT_LIMIT = 50

MAX_LIMIT = 100


@router.get("/{workspace_id}/issues/{issue_id}/github-links", response_model=CursorPage[IssueLinkRead])
def list_issue_links(
    issue_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    cursor: Annotated[Optional[str], Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> CursorPage[IssueLinkRead]:
    """The pull requests that mention this issue, newest first.

    Stacks are worked out among the pull requests on the page, which at the default
    size holds every pull request a real issue gathers.

    The issue is loaded first so that an issue in a team the caller is outside
    gives the same 404 as one that does not exist, rather than an empty list which
    would confirm the id.
    """
    issue = repositories.issues.get(context.workspace_id, issue_id)
    if issue is None:
        raise not_found()
    if not can_see_issue(repositories, context, issue):
        raise not_found()

    scope = f"github-links:{context.workspace_id}:{issue_id}"
    page = repositories.github.list_links_for_issue(
        context.workspace_id,
        issue_id,
        limit=limit,
        start_key=resume_key(cursor, scope),
    )
    key = current(repositories.teams, issue).key
    links = [IssueLink.model_validate({**dict(row), "issue_key": key}) for row in page.items]
    pr_status.request_reconcile(repositories, context.workspace_id, links)
    return CursorPage(
        items=link_reads(links),
        next_cursor=encode_start_key(page.last_evaluated_key, scope=scope),
    )


@router.post("/{workspace_id}/issues/{issue_id}/github-links/unlink", response_model=PullRequestUnlinkRead)
def unlink_issue_pull_request(
    payload: PullRequestUnlinkCreate,
    issue_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> PullRequestUnlinkRead:
    """Unlink a pull request that named the wrong issue, and keep it from linking again.

    The link id travels in the body rather than the path because it carries a `#`.
    The caller must be able to write in the issue's team; a link that is not this
    issue's answers the same 404 an unknown one does.
    """
    outcome = unlink_pull_request(repositories, context, issue_id, payload.link_id, revert_status=payload.revert_status)
    return unlinked_read(repositories, outcome)
