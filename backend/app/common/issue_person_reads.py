"""A person's issues read from their own index, or a sign that they hold too many for one read.

A keyed read takes at most `KEYED_READ_CAP` entries of a person's index and
filters them afterwards, so past the cap it leaves out matches without a sign of
it. This asks for one entry more, so a list learns from the same read that the
index holds more, and pages the teams instead.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Collection, Optional

from app.common import issue_keyed_reads
from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.db.dynamo.issues import Issue
from app.common.filter_resolution import SUBSCRIPTION_READ_CAP
from app.common.issue_filters import IssueFilter
from app.common.issue_keys import current_all


@dataclass(frozen=True)
class PersonRead:
    """What a person's own index answered for one list.

    Attributes:
        rows: The candidate issues, or `None` when the list has to read the teams.
        overflows: Whether that is because the person holds more than one keyed read takes.
        outlined: Whether the rows carry only the attributes asked for, so a page of them has to be read in full.
    """

    rows: Optional[list[Issue]]
    overflows: bool = False
    outlined: bool = False


def person_read(
    repositories: Repositories,
    context: AuthzContext,
    wanted: IssueFilter,
    subscribed: bool,
    teams: list[str],
    attributes: Optional[Collection[str]] = None,
    page: int = 0,
) -> PersonRead:
    """The candidate rows of a person-keyed list, unless the person holds more than one read takes.

    Chooses the index by the same precedence as `keyed_rows`, which still answers
    a list naming its issues by id. Rows in teams the caller may not read are
    dropped here.

    Args:
        repositories: The request's repository bundle.
        context: The caller's workspace and identity.
        wanted: The resolved filter.
        subscribed: Whether only the caller's own subscriptions are wanted.
        teams: The teams the caller may read.
        attributes: What to read of each issue in an index that holds the issues
            themselves, or `None` for all of it.
        page: The page size asked for. A person with no more assigned issues than
            this has them read whole in one query, since an outline would only
            have the same issues read again in full.

    Returns:
        The rows, or none of them with whether the index held too many.
    """
    workspace_id = context.workspace_id
    cap = issue_keyed_reads.KEYED_READ_CAP
    window = cap + 1
    creator = issue_keyed_reads.single(wanted.creator_ids)
    assignee = issue_keyed_reads.single(wanted.assignee_ids)
    if not subscribed and (wanted.match != "all" or wanted.issue_ids or (creator is None and assignee is None)):
        return PersonRead(issue_keyed_reads.keyed_rows(repositories, context, wanted, subscribed, teams))
    outlined = False
    if not subscribed and creator is None and assignee is not None:
        rows = repositories.issues.iter_for_assignee(
            workspace_id, assignee, max_items=window if attributes is None else min(page + 1, window)
        )
        outlined = attributes is not None and len(rows) > page
        if outlined:
            rows = repositories.issues.iter_for_assignee(
                workspace_id, assignee, max_items=window, attributes=attributes
            )
        if len(rows) > cap:
            return PersonRead(None, overflows=True)
    else:
        if subscribed or creator is None:
            ids = repositories.subscriptions.issue_ids_for_user(workspace_id, context.user_id, max_items=window)
        else:
            ids = repositories.issues.issue_ids_created_by(workspace_id, creator, max_items=window)
        if len(ids) > cap:
            return PersonRead(None, overflows=True)
        rows = list(repositories.issues.get_many(workspace_id, ids).values())
    allowed = set(teams)
    held = current_all(repositories.teams, (issue for issue in rows if issue.team_id in allowed))
    return PersonRead(held, outlined=outlined)


def match_subscriptions(repositories: Repositories, context: AuthzContext, wanted: IssueFilter) -> IssueFilter:
    """The resolved filter also keeping only the issues the caller subscribes to.

    For a list that reads the teams because the caller follows too many issues
    for a keyed read, so each issue is matched after the read.

    Args:
        repositories: The request's repository bundle.
        context: The caller's workspace and identity.
        wanted: The resolved filter, whose every condition must hold.

    Returns:
        The filter with the caller as its subscriber and their subscribed ids attached.
    """
    me = context.user_id
    ids = repositories.subscriptions.issue_ids_for_user(context.workspace_id, me, max_items=SUBSCRIPTION_READ_CAP)
    return replace(
        wanted,
        subscriber_ids=frozenset({me}),
        subscribed_issue_ids={**(wanted.subscribed_issue_ids or {}), me: frozenset(ids)},
    )
