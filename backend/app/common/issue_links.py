"""Link list, create and delete, shared by the link routes and the MCP tools.

Held in `common` because the integrations image may not import another domain's
code, and a link an agent adds must leave the same activity row, duplicate close
and blocked count a person's link does.
"""

from __future__ import annotations

from typing import Iterable

from fastapi import HTTPException, status

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.schemas.issues import LinkCreate, LinkRead, LinkStatusRead
from app.common.db.dynamo.activity import build_activity
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.relations import Relation
from app.common.issue_keys import current
from app.common.issue_privacy import can_see_issue
from app.common.issue_rules import (
    TRIAGE_STATUS_CATEGORY,
    TRIAGE_STATUS_ID,
    TRIAGE_STATUS_NAME,
    load_visible_issue,
    not_found,
    require_team_member,
    unprocessable,
)
from app.common.relation_effects import (
    blocked_side,
    blocking_side,
    close_as_duplicate,
    issue_reference,
    recount_blocked,
    recount_blocking,
    recount_relations,
)


def list_links(repositories: Repositories, context: AuthzContext, issue_id: str) -> list[LinkRead]:
    """Every link touching one visible issue, in both directions.

    The far sides are fetched in one batch so a page of links costs two calls
    rather than one per row, and a link whose target the caller cannot see is left
    out: the link is only meaningful if the issue it names is readable.
    """
    load_visible_issue(repositories, context, issue_id)
    relations = repositories.relations.list_for_issue(context.workspace_id, issue_id)
    targets = repositories.issues.get_many(context.workspace_id, [relation.target_issue_id for relation in relations])
    visible = {key: row for key, row in targets.items() if can_see_issue(repositories, context, row)}
    statuses = link_statuses(repositories, context.workspace_id, visible.values())
    links = []
    for relation in relations:
        target = visible.get(relation.target_issue_id)
        if target is None:
            continue
        links.append(LinkRead.from_row(relation, current(repositories.teams, target), target_status(statuses, target)))
    return links


def link_statuses(repositories: Repositories, workspace_id: str, issues: Iterable[Issue]) -> dict[str, LinkStatusRead]:
    """The status of every named issue's team, keyed by status id.

    One read per distinct team rather than per link, and across teams, because a
    link may point anywhere in the workspace the caller can see.
    """
    found: dict[str, LinkStatusRead] = {}
    for team_id in dict.fromkeys(issue.team_id for issue in issues):
        for row in repositories.team_config.list_statuses(workspace_id, team_id):
            found[row.status_id] = LinkStatusRead(
                id=row.status_id, name=row.name, category=row.category, color=row.color, icon=row.icon
            )
    return found


TRIAGE_LINK_STATUS = LinkStatusRead(id=TRIAGE_STATUS_ID, name=TRIAGE_STATUS_NAME, category=TRIAGE_STATUS_CATEGORY)
"""What a link shows for a far side that waits in triage, whose real status stays hidden."""


def target_status(statuses: dict[str, LinkStatusRead], target: Issue) -> LinkStatusRead | None:
    """The status a link shows for its far side: triage while it waits there, else its own."""
    if target.in_triage:
        return TRIAGE_LINK_STATUS
    return statuses.get(target.status_id)


def create_link(repositories: Repositories, context: AuthzContext, issue_id: str, payload: LinkCreate) -> LinkRead:
    """Link two issues, idempotently on the same pair and type.

    The caller must be able to write in the source's team and read the target's,
    so a member of one team cannot attach an issue they merely know the id of.
    A target they cannot see is a 404 rather than a 403, keeping ids unguessable.
    """
    issue = load_visible_issue(repositories, context, issue_id)
    require_team_member(repositories, context, issue.team_id)

    if payload.target_issue_id == issue_id:
        raise unprocessable("An issue cannot link to itself")

    target = repositories.issues.get(context.workspace_id, payload.target_issue_id)
    if target is None or not can_see_issue(repositories, context, target):
        raise not_found()

    relation = repositories.relations.link(
        context.workspace_id,
        issue_id,
        payload.type,
        payload.target_issue_id,
        context.user_id,
    )
    repositories.activity.record(
        build_activity(
            context.workspace_id,
            issue.team_id,
            issue_id,
            context.user_id,
            "link_added",
            field=payload.type,
            to_value=issue_reference(repositories, target),
            source=context.source,
        )
    )
    if payload.type == "duplicate_of":
        close_as_duplicate(repositories, context.workspace_id, context.user_id, issue, context.source)
    blocked = blocked_side(relation)
    if blocked is not None:
        recount_blocked(repositories, context.workspace_id, blocked)
    blocker = blocking_side(relation)
    if blocker is not None:
        recount_blocking(repositories, context.workspace_id, blocker)
    recount_relations(repositories, context.workspace_id, issue_id)
    recount_relations(repositories, context.workspace_id, payload.target_issue_id)
    statuses = link_statuses(repositories, context.workspace_id, [target])
    return LinkRead.from_row(relation, current(repositories.teams, target), target_status(statuses, target))


def delete_link(repositories: Repositories, context: AuthzContext, issue_id: str, link_id: str) -> Relation:
    """Remove a link, both directions at once, answering the removed row of this issue.

    The caller must be able to write in the issue's team. The removal is recorded on
    the issue's history naming the far side whole, and both sides of a
    blocking link are recounted so each marker clears when its last link goes.
    An unknown link id is the same 404 an invisible issue is.
    """
    issue = load_visible_issue(repositories, context, issue_id)
    require_team_member(repositories, context, issue.team_id)

    removed = repositories.relations.delete_link(context.workspace_id, issue_id, link_id, removed_by=context.user_id)
    if removed is None:
        raise not_found()

    target = repositories.issues.get(context.workspace_id, removed.target_issue_id)
    repositories.activity.record(
        build_activity(
            context.workspace_id,
            issue.team_id,
            issue_id,
            context.user_id,
            "link_removed",
            field=removed.relation_type,
            from_value=(
                issue_reference(repositories, target)
                if target is not None
                else {"id": removed.target_issue_id, "key": "", "title": ""}
            ),
            source=context.source,
        )
    )
    blocked = blocked_side(removed)
    if blocked is not None:
        recount_blocked(repositories, context.workspace_id, blocked)
    blocker = blocking_side(removed)
    if blocker is not None:
        recount_blocking(repositories, context.workspace_id, blocker)
    recount_relations(repositories, context.workspace_id, issue_id)
    recount_relations(repositories, context.workspace_id, removed.target_issue_id)
    return removed


def delete_link_by_id(repositories: Repositories, context: AuthzContext, link_id: str) -> Relation:
    """Remove a link named by its id alone, both directions at once, answering the removed row.

    The link is removed from the side of an issue the caller can see, preferring a
    side whose team the caller may write in. An unknown id and a link between
    issues the caller cannot see are the same 404, so the refusal reveals nothing
    a caller could not already read from `list_links`.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        link_id: The id both rows of the link share.

    Returns:
        The removed row of the side the link was removed from.

    Raises:
        HTTPException: 404 when no visible issue holds the link, 403 when the caller
            may write on neither side.
    """
    visible: list[Relation] = []
    for row in repositories.relations.rows_of_link(context.workspace_id, link_id):
        issue = repositories.issues.get(context.workspace_id, row.issue_id)
        if issue is not None and can_see_issue(repositories, context, issue):
            visible.append(row)
    if not visible:
        raise not_found()
    *others, last = visible
    for row in others:
        try:
            return delete_link(repositories, context, row.issue_id, link_id)
        except HTTPException as exc:
            if exc.status_code != status.HTTP_403_FORBIDDEN:
                raise
    return delete_link(repositories, context, last.issue_id, link_id)
