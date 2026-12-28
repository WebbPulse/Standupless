"""The CSV export route: the issue list's filters, answered as CSV a page at a time.

Registered ahead of the issue routes so `export` is not read as an issue id. The
body is JSON carrying the CSV text and the next cursor rather than a raw CSV
stream, because a function behind the HTTP API answers buffered and size capped,
and a cursor in the body needs no exposed header for the browser to read it.
"""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.common.api.dependencies.authz import AuthzContext, Capability, require
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.issue_filters import UnknownStatusCategory, build_issue_filter
from app.common.issue_key_lists import issue_ids_for_keys
from app.common.issue_rules import unprocessable
from app.domains.issues.export import DEFAULT_ROWS, MAX_ROWS, export_page

router = APIRouter()

Values = Annotated[Optional[list[str]], Query()]
"""A repeatable query parameter: `k=a&k=b` is any of `a` or `b`."""


class IssueExportRead(BaseModel):
    """One page of a CSV export.

    `csv` is RFC 4180 text with CRLF line endings, and the first page starts with
    the header row, so the pages concatenated in order are the whole file. The
    export is finished when `next_cursor` is null; a page may hold no rows and still
    carry a cursor when it stopped at its read budget.
    """

    csv: str
    rows: int
    next_cursor: Optional[str] = None


@router.get("/{workspace_id}/issues/export", response_model=IssueExportRead)
def export_issues(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    team_id: Annotated[Optional[str], Query()] = None,
    include_sub_teams: Annotated[bool, Query()] = False,
    status_id: Values = None,
    status_id_not: Values = None,
    status_category: Values = None,
    status_category_not: Values = None,
    assignee_id: Values = None,
    assignee_id_not: Values = None,
    creator_id: Values = None,
    creator_id_not: Values = None,
    subscriber_id: Values = None,
    subscriber_id_not: Values = None,
    label_id: Values = None,
    label_id_not: Values = None,
    label_id_all: Values = None,
    parent_id: Values = None,
    parent_id_not: Values = None,
    has_sub_issues: Annotated[Optional[bool], Query()] = None,
    release_held: Annotated[Optional[bool], Query()] = None,
    priority: Values = None,
    priority_not: Values = None,
    cycle_id: Values = None,
    cycle_id_not: Values = None,
    project_id: Values = None,
    project_id_not: Values = None,
    project_milestone_id: Values = None,
    project_milestone_id_not: Values = None,
    estimate: Values = None,
    estimate_not: Values = None,
    sla_status: Values = None,
    due_before: Annotated[Optional[str], Query()] = None,
    due_after: Annotated[Optional[str], Query()] = None,
    team_id_in: Values = None,
    team_id_not: Values = None,
    issue_id: Values = None,
    key: Values = None,
    created_after: Annotated[Optional[str], Query()] = None,
    created_before: Annotated[Optional[str], Query()] = None,
    updated_after: Annotated[Optional[str], Query()] = None,
    updated_before: Annotated[Optional[str], Query()] = None,
    completed_after: Annotated[Optional[str], Query()] = None,
    completed_before: Annotated[Optional[str], Query()] = None,
    cycle_added: Values = None,
    cycle_added_not: Values = None,
    cycle_added_after: Annotated[Optional[str], Query()] = None,
    cycle_added_before: Annotated[Optional[str], Query()] = None,
    content: Annotated[Optional[str], Query(max_length=200)] = None,
    content_not: Annotated[Optional[str], Query(max_length=200)] = None,
    q: Annotated[Optional[str], Query()] = None,
    is_blocked: Annotated[Optional[bool], Query()] = None,
    is_blocking: Annotated[Optional[bool], Query()] = None,
    has_relation: Values = None,
    customer_id: Values = None,
    customer_id_not: Values = None,
    customer_status_id: Values = None,
    customer_status_id_not: Values = None,
    customer_tier_id: Values = None,
    customer_tier_id_not: Values = None,
    customer_revenue_min: Annotated[Optional[int], Query(ge=0)] = None,
    customer_revenue_max: Annotated[Optional[int], Query(ge=0)] = None,
    customer_size_min: Annotated[Optional[int], Query(ge=0)] = None,
    customer_size_max: Annotated[Optional[int], Query(ge=0)] = None,
    customer_request_count_min: Annotated[Optional[int], Query(ge=0)] = None,
    customer_request_count_max: Annotated[Optional[int], Query(ge=0)] = None,
    customer_important: Annotated[Optional[bool], Query()] = None,
    release_id: Values = None,
    release_id_not: Values = None,
    match: Annotated[Optional[str], Query()] = None,
    groups: Annotated[Optional[str], Query(max_length=8000)] = None,
    include_archived: Annotated[bool, Query()] = False,
    archived_only: Annotated[bool, Query()] = False,
    include_triage: Annotated[bool, Query()] = False,
    triage_only: Annotated[bool, Query()] = False,
    cursor: Annotated[Optional[str], Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_ROWS)] = DEFAULT_ROWS,
) -> IssueExportRead:
    """One page of the CSV of every issue the caller may see that the filters keep.

    The filters are the issue list's, so a team list or a saved view exports
    exactly what it shows by sending its own query. Without `team_id` the export
    spans every team the caller can read, which for a workspace admin is the whole
    workspace, and `include_sub_teams` adds the named team's visible sub-teams as
    the rolled-up list shows them. Rows come in team order, then by issue number, whatever the list's
    sort, because that order is what lets each page continue a key-bounded read.

    Issues awaiting triage are left out unless `include_triage` is set, as the
    list leaves them out, and `triage_only` exports nothing but them. A triage
    issue's row shows the synthetic Triage status rather than its hidden one.
    """
    try:
        wanted = build_issue_filter(
            user_id=context.user_id,
            status_id=status_id,
            status_id_not=status_id_not,
            status_category=status_category,
            status_category_not=status_category_not,
            assignee_id=assignee_id,
            assignee_id_not=assignee_id_not,
            creator_id=creator_id,
            creator_id_not=creator_id_not,
            label_id=label_id,
            label_id_not=label_id_not,
            label_id_all=label_id_all,
            priority=priority,
            priority_not=priority_not,
            parent_id=parent_id,
            parent_id_not=parent_id_not,
            has_sub_issues=has_sub_issues,
            release_held=release_held,
            subscriber_id=subscriber_id,
            subscriber_id_not=subscriber_id_not,
            cycle_id=cycle_id,
            cycle_id_not=cycle_id_not,
            project_id=project_id,
            project_id_not=project_id_not,
            project_milestone_id=project_milestone_id,
            project_milestone_id_not=project_milestone_id_not,
            estimate=estimate,
            estimate_not=estimate_not,
            sla_status=sla_status,
            due_before=due_before,
            due_after=due_after,
            team_id_in=team_id_in,
            team_id_not=team_id_not,
            issue_id=issue_ids_for_keys(repositories, context, issue_id, key),
            created_after=created_after,
            created_before=created_before,
            updated_after=updated_after,
            updated_before=updated_before,
            completed_after=completed_after,
            completed_before=completed_before,
            cycle_added=cycle_added,
            cycle_added_not=cycle_added_not,
            cycle_added_after=cycle_added_after,
            cycle_added_before=cycle_added_before,
            content=content,
            content_not=content_not,
            q=q,
            include_archived=include_archived,
            archived_only=archived_only,
            include_triage=include_triage,
            triage_only=triage_only,
            is_blocked=is_blocked,
            is_blocking=is_blocking,
            has_relation=has_relation,
            customer_id=customer_id,
            customer_id_not=customer_id_not,
            customer_status_id=customer_status_id,
            customer_status_id_not=customer_status_id_not,
            customer_tier_id=customer_tier_id,
            customer_tier_id_not=customer_tier_id_not,
            customer_revenue_min=customer_revenue_min,
            customer_revenue_max=customer_revenue_max,
            customer_size_min=customer_size_min,
            customer_size_max=customer_size_max,
            customer_request_count_min=customer_request_count_min,
            customer_request_count_max=customer_request_count_max,
            customer_important=customer_important,
            release_id=release_id,
            release_id_not=release_id_not,
            match=match,
            groups=groups,
        )
    except UnknownStatusCategory as exc:
        raise unprocessable(str(exc)) from exc
    page = export_page(
        repositories,
        context,
        wanted,
        team_id=team_id,
        cursor=cursor,
        limit=limit,
        include_sub_teams=include_sub_teams,
    )
    return IssueExportRead(csv=page.csv, rows=page.rows, next_cursor=page.next_cursor)
