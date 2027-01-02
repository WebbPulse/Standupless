"""The inbox notice for an issue that nobody was there to see refused.

A GitHub issue, an intake mail and a recurring issue arrive with no person waiting
for the answer, so when the workspace's issue cap turns one away it is not retried
and somebody is told instead: the person who set the source up, or every admin once
that person is gone.
"""

from __future__ import annotations

from webbpulse.dynamodb import new_ulid

from app.common.api.dependencies.repositories import Repositories
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.inbox import Notification, inbox_partition, instant

KIND = "issue_limit_reached"

ADMIN_ROLES = frozenset({"owner", "admin"})

NOTICE_SCOPE = "issue_limit_notice"

QUIET_SECONDS = 24 * 60 * 60
"""How long one source stays quiet after a notice, so a busy repository is one row a day."""


def tell(
    repositories: Repositories, workspace_id: str, set_up_by: str, sentence: str, *, once_a_day: str | None = None
) -> int:
    """Put `sentence` in the inbox of whoever set the source up, answering how many people were told.

    `once_a_day` names the source, and a second notice for it within a day is
    dropped. Leave it out when each refusal is the only record of what was lost.
    """
    if once_a_day is not None and not repositories.idempotency.claim(
        workspace_id, NOTICE_SCOPE, once_a_day, ttl_seconds=QUIET_SECONDS
    ):
        return 0
    now = utc_now()
    people = _recipients(repositories, workspace_id, set_up_by)
    for user_id in people:
        repositories.inbox.create(
            Notification(
                ws_user=inbox_partition(workspace_id, user_id),
                notification_id=new_ulid(),
                workspace_id=workspace_id,
                kind=KIND,
                issue_title=sentence,
                team_id="",
                actor_id="",
                actor_name="",
                recipient_id=user_id,
                created_at=now,
                unread_at=instant(now),
            )
        )
    return len(people)


def _recipients(repositories: Repositories, workspace_id: str, set_up_by: str) -> list[str]:
    """The person who set a source up while they are an active member, or else every active admin."""
    membership = repositories.memberships.get(workspace_id, set_up_by)
    if membership is not None and not membership.is_suspended:
        return [set_up_by]
    return [
        row.user_id
        for row in repositories.memberships.list_members(workspace_id)
        if row.role in ADMIN_ROLES and not row.is_suspended
    ]
