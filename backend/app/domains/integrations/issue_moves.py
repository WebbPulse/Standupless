"""The write that moves one issue to the status a pull request event chose.

Kept apart from the decision to move, because a move is made in two places: at
once, by the delivery that caused it, and later, by the verified deploy a rule
waits for.
"""

from __future__ import annotations

from app.common.api.dependencies.repositories import Repositories
from app.common.change_source import GITHUB
from app.common.db.dynamo.activity import build_activity
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.team_config import Status
from app.common.issue_triage import accept_on_transition
from app.common.sla import apply_sla


def move_issue(
    repositories: Repositories,
    issue: Issue,
    target: str,
    target_status: Status | None,
    *,
    actor_kind: str = GITHUB,
    source: str = GITHUB,
) -> str | None:
    """Write the move and its activity, answering the status moved to, or `None` when nothing moved.

    An issue waiting in triage leaves it through the accept checks a person's
    accept runs, so one its team would refuse may take the status and stay there.

    Args:
        repositories: The repositories, for the issue, its SLA and its activity.
        issue: The issue as read, which the write is conditional on.
        target: The status to move to.
        target_status: That status's row, or `None` when the team has none by that id.
        actor_kind: Who the activity says moved it.
        source: Where the activity says the move came from.

    Returns:
        The status the issue moved to, or `None` when it stays in triage where it was.

    Raises:
        IssueWriteConflict: When another write landed on the issue since it was read.
    """
    previous = issue.status_id
    moved = issue.model_copy(
        update={"status_id": target, "updated_at": utc_now(), "updated_by": None, "updated_source": source}
    )
    triage_outcome = accept_on_transition(repositories, moved, target_status.category if target_status else None)
    if moved.in_triage and target == previous:
        return None
    apply_sla(repositories, issue, moved)
    repositories.issues.replace(moved)
    changes = [("status_id", previous, target)] if target != previous else []
    if triage_outcome is not None:
        changes.append(("triage", "pending", triage_outcome))
    repositories.activity.record_many(
        [
            build_activity(
                issue.workspace_id,
                issue.team_id,
                issue.issue_id,
                actor_kind,
                "field_changed",
                actor_kind=actor_kind,
                source=source,
                field=field,
                from_value=before,
                to_value=after,
            )
            for field, before, after in changes
        ]
    )
    return target
