"""Whether a person holds more issues than one keyed read gathers.

A keyed read takes at most `KEYED_READ_CAP` entries of a person's index and
filters them afterwards, so past the cap it leaves out matches without a sign of
it. A list asks here first and pages the teams instead when the index holds more.
"""

from __future__ import annotations

from app.common import issue_keyed_reads
from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.issue_filters import IssueFilter


def person_index_overflows(
    repositories: Repositories, context: AuthzContext, wanted: IssueFilter, subscribed: bool
) -> bool:
    """Whether the person index `keyed_rows` would read holds more entries than it takes.

    Chooses the index by the same precedence as `keyed_rows`. DynamoDB counts the
    entries and stops one past the cap, so no row is returned and the cost stays
    bounded however many issues the person holds.

    Args:
        repositories: The request's repository bundle.
        context: The caller's workspace and identity.
        wanted: The resolved filter.
        subscribed: Whether only the caller's own subscriptions are wanted.

    Returns:
        True when a keyed read would be cut short, False when it is whole or
        when no person index answers this filter.
    """
    workspace_id = context.workspace_id
    cap = issue_keyed_reads.KEYED_READ_CAP
    if subscribed:
        return repositories.subscriptions.count_for_user(workspace_id, context.user_id, up_to=cap + 1) > cap
    if wanted.match != "all" or wanted.issue_ids:
        return False
    if (creator := issue_keyed_reads.single(wanted.creator_ids)) is not None:
        return repositories.issues.count_created_by(workspace_id, creator, up_to=cap + 1) > cap
    if (assignee := issue_keyed_reads.single(wanted.assignee_ids)) is not None:
        return repositories.issues.count_for_assignee(workspace_id, assignee, up_to=cap + 1) > cap
    return False
