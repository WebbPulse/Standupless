"""The anonymous reads a share token opens, and nothing else.

These carry no authorization dependency at all. The token is the whole credential,
and every route is in `PUBLIC_ROUTES` in the route contract fixture, so another
appearing there is a diff a reviewer has to accept.

The three `POST` reads take the token in the JSON body, because a path is written
to access logs, spans and referrers and a body is not. The three `GET` reads that
take it in the path are deprecated: no first-party page calls them, and they answer
only so a page loaded before the change keeps reading.

The bound is structural rather than checked. None of these routes takes an issue
id, a view id, a team id or a workspace id, so a reader holding a token for one
issue has no way to name another: the only identifier they can supply is the token
itself, and it resolves to exactly one row.

The answer never depends on who is asking. A signed-in reader following a share
link gets the same body an anonymous one does, because a share that rendered
differently for a member would become a way to probe membership.
"""

from __future__ import annotations

from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, Path, Query

from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.api.pagination import decode_offset_cursor, encode_offset_cursor
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.share_links import ShareLinkView
from app.common.download_allowance import downloads_blocked_until
from app.common.issue_filters import UnknownStatusCategory
from app.common.issue_keys import current
from app.domains.views.schemas.share import (
    DEFAULT_SHARED_PAGE,
    MAX_SHARED_PAGE,
    SharedIssue,
    SharedTarget,
    SharedViewPage,
    ShareTokenBody,
    ShareViewBody,
)
from app.domains.views.share_service import (
    DEFAULT_SORT,
    MAX_SHARED_COMMENTS,
    comment_reads,
    issue_read,
    issue_summary,
    resolve_link,
    share_not_found,
    shared_issue_filter,
    shared_issues,
    shared_media,
)

router = APIRouter(prefix="/api/shared", tags=["shared"])


@router.post("/target", response_model=SharedTarget)
def read_shared_target(
    body: ShareTokenBody,
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> SharedTarget:
    """What the token in the body resolves to: its kind, title, team and workspace name."""
    return _target_of(repositories, body.token)


@router.post("/issue", response_model=SharedIssue)
def read_shared_issue(
    body: ShareTokenBody,
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> SharedIssue:
    """The one issue the token in the body names, with its comments."""
    return _issue_of(repositories, body.token)


@router.post("/view", response_model=SharedViewPage)
def read_shared_view(
    body: ShareViewBody,
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> SharedViewPage:
    """One page of the issues the token in the body lists."""
    return _view_page_of(repositories, body.token, cursor=body.cursor, limit=body.limit)


@router.get("/{token}", response_model=SharedTarget, deprecated=True)
def read_shared_target_by_path(
    repositories: Annotated[Repositories, Depends(get_repositories)],
    token: str = Path(..., min_length=1),
) -> SharedTarget:
    """The same answer as `POST /api/shared/target`, for a page loaded before it existed."""
    return _target_of(repositories, token)


@router.get("/{token}/issue", response_model=SharedIssue, deprecated=True)
def read_shared_issue_by_path(
    repositories: Annotated[Repositories, Depends(get_repositories)],
    token: str = Path(..., min_length=1),
) -> SharedIssue:
    """The same answer as `POST /api/shared/issue`, for a page loaded before it existed."""
    return _issue_of(repositories, token)


@router.get("/{token}/view", response_model=SharedViewPage, deprecated=True)
def read_shared_view_by_path(
    repositories: Annotated[Repositories, Depends(get_repositories)],
    token: str = Path(..., min_length=1),
    cursor: Optional[str] = Query(default=None),
    limit: int = Query(default=DEFAULT_SHARED_PAGE, ge=1, le=MAX_SHARED_PAGE),
) -> SharedViewPage:
    """The same answer as `POST /api/shared/view`, for a page loaded before it existed."""
    return _view_page_of(repositories, token, cursor=cursor, limit=limit)


def _target_of(repositories: Repositories, token: str) -> SharedTarget:
    """What one token resolves to, and the minimum needed to render a heading.

    Loaded first by the public page so the client knows which of the two follow-up
    reads to make. It answers names rather than ids, so learning that a token is
    valid teaches nothing that can be spent on another route.
    """
    link = resolve_link(repositories, token)
    workspace = repositories.workspaces.get(link.workspace_id)
    team = repositories.teams.get(link.workspace_id, link.team_id)

    return SharedTarget(
        target_type="issue" if link.target_type == "issue" else "view",
        title=link.title,
        workspace_name=workspace.name if workspace is not None else "",
        team_name=team.name if team is not None else "",
        shared_at=link.created_at,
    )


def _issue_of(repositories: Repositories, token: str) -> SharedIssue:
    """The one issue a token names, with its comments.

    A token for a view answers the shared 404 rather than a 400, so the two kinds of
    token are indistinguishable to someone probing with a guessed value.
    """
    link = resolve_link(repositories, token)
    if link.target_type != "issue":
        raise share_not_found()

    issue = repositories.issues.get(link.workspace_id, link.target_id)
    if issue is None or issue.team_id != link.team_id:
        raise share_not_found()

    comments = repositories.comments.iter_for_issue(link.workspace_id, issue.issue_id, max_items=MAX_SHARED_COMMENTS)
    authors = repositories.users.get_many([comment.author_id for comment in comments])
    assignee = repositories.users.get(issue.assignee_id) if issue.assignee_id else None

    shared = issue_read(
        current(repositories.teams, issue),
        status_row=repositories.team_config.get_status(link.workspace_id, issue.team_id, issue.status_id),
        labels=_labels_for(repositories, link, issue),
        assignee=assignee,
        comments=comment_reads(comments, authors),
    )
    shared.media = shared_media(link.workspace_id, issue.issue_id, [issue.body or "", *(row.body for row in comments)])
    if shared.media:
        shared.downloads_blocked_until = downloads_blocked_until(repositories, link.workspace_id)
    return shared


def _view_page_of(repositories: Repositories, token: str, *, cursor: Optional[str], limit: int) -> SharedViewPage:
    """One page of the issues a shared view or filter selects, inside its one team.

    The team comes off the link rather than off the view, so a view edited to
    point somewhere else after the link was minted still reads the team the
    share was published against. That is what keeps a share's blast radius fixed at
    the moment a person decided to publish it.

    A saved view's link applies the view's live filter and sort, so the reader sees
    what the view shows its team. A filter link replays the snapshot it was minted
    with. Either way only issues the filter selects are listed, and a filter whose
    team no longer agrees with the link's answers the 404 rather than widening.
    """
    link = resolve_link(repositories, token)
    filter_values, sort = _listing_of(repositories, link)

    try:
        wanted = shared_issue_filter(filter_values, created_by=link.created_by)
    except UnknownStatusCategory as exc:
        raise share_not_found() from exc

    scope = _cursor_scope(link, sort, wanted.fingerprint())
    start = decode_offset_cursor(cursor, scope)
    issues, more = shared_issues(
        repositories,
        workspace_id=link.workspace_id,
        team_id=link.team_id,
        wanted=wanted,
        sort=sort,
        offset=start,
        limit=limit,
    )

    assignees = repositories.users.get_many([issue.assignee_id for issue in issues if issue.assignee_id])
    statuses = {
        status_row.status_id: status_row
        for status_row in repositories.team_config.list_statuses(link.workspace_id, link.team_id)
    }

    return SharedViewPage(
        issues=[
            issue_summary(
                current(repositories.teams, issue),
                status_row=statuses.get(issue.status_id),
                assignee=assignees.get(issue.assignee_id) if issue.assignee_id else None,
            )
            for issue in issues
        ],
        next_cursor=encode_offset_cursor(start + len(issues), scope) if more else None,
    )


def _listing_of(repositories: Repositories, link: ShareLinkView) -> tuple[dict[str, Any], str]:
    """The filter and sort one listing link reads with, or the shared 404.

    A view link reads its view's current filter, and answers the 404 once the view
    is gone or has moved team. A filter link reads its snapshot. An issue link has
    no listing at all and answers the same 404, so the kinds are indistinguishable
    to someone probing with a guessed token.
    """
    if link.target_type == "filter":
        if link.target_id != link.team_id:
            raise share_not_found()
        return _pinned(link.filter, link.team_id), link.sort or DEFAULT_SORT
    if link.target_type != "view":
        raise share_not_found()

    view = repositories.views.get(link.workspace_id, _view_key_of(link))
    if view is None or view.team_id != link.team_id or view.lists_projects:
        raise share_not_found()
    return _pinned(view.filter, link.team_id), view.ordering or view.sort or DEFAULT_SORT


def _pinned(filter_values: dict[str, Any], team_id: str) -> dict[str, Any]:
    """A filter held to the link's team, or the shared 404 when it strays.

    A filter naming another team is refused rather than read, so a view edited to
    point elsewhere cannot widen a link published against this one.
    """
    if filter_values.get("team_id") not in (None, "", team_id):
        raise share_not_found()
    return filter_values


def _cursor_scope(link: ShareLinkView, sort: str, fingerprint: str) -> str:
    """The scope a shared listing's cursors are stamped with.

    Keyed on the link itself, so a cursor minted under one share cannot be handed
    back on another, and on the filter and sort, so a view edited between pages
    starts over rather than skipping rows.
    """
    return f"shared:{link.token_hash}:{sort}:{fingerprint}"


def _view_key_of(link: ShareLinkView) -> str:
    """The sort key the shared view is filed under.

    Only the team spelling is tried, because `shareable_view` refuses a personal
    view at create time: a view with no team has no bound that survives its
    creator's membership changing, so no link can name one.
    """
    from app.common.db.dynamo.views import team_view_key

    return team_view_key(link.team_id, link.target_id)


def _labels_for(repositories: Repositories, link: ShareLinkView, issue: Issue) -> list[Any]:
    """The label rows one shared issue carries, in the team's own order.

    Read from the team's label set and filtered to the issue's ids rather than
    fetched one by one, so the read is one query whatever the issue carries.
    """
    if not issue.label_ids:
        return []
    wanted = set(issue.label_ids)
    return [
        label
        for label in repositories.team_config.list_labels(link.workspace_id, link.team_id)
        if label.label_id in wanted
    ]
