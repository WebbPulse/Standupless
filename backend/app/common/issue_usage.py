"""The one way an issue row is added, freed or removed, so a capped workspace's issue count stays true.

`plan_limits.issue_limit_of` caps a free workspace's unarchived issues while Pro is
on sale. For such a workspace every write here moves the `issues` usage row in the
same transaction as the issue, through `plan_usage.commit`, so two creates racing
for the last slot land exactly one. Everywhere else, with the switch off or on a
plan with no cap, each function is the plain repository call and nothing is counted.

The count row needs no backfill. A workspace that has none gets it from a strongly
consistent count of its own issues the first time it adds one, so the cap starts
from what the workspace really holds. Giving room back never depends on the count:
with no row there is nothing to move, and when the row stays contended the issue is
still archived or deleted and the row is dropped, so the next create counts again.

`tests/common/test_issue_usage_guard.py` holds that nothing else calls these
repository writes directly.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from fastapi import HTTPException, status
from webbpulse.dynamodb import ConditionFailed, TransactionCanceled

from app.common.api.dependencies.repositories import Repositories
from app.common.core.config import settings
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.tables import ISSUES
from app.common.db.dynamo.workspaces import Workspace
from app.common.plan_limits import IssueResource, is_plan_limit, issue_limit_of
from app.common.plan_usage import Delta, commit, ensure_room

ATTEMPTS = 8
"""How many times one issue write is tried while others move the same workspace's count."""

PAUSE_SECONDS = 0.02
"""The longest first wait between tries, doubling after each."""

TAKEN = Delta(IssueResource.ISSUES, 1)

FREED = Delta(IssueResource.ISSUES, -1)


def is_capped(repositories: Repositories, workspace_id: str) -> bool:
    """Whether the workspace's plan caps its issues right now, reading nothing while the switch is off."""
    return settings.pro_on_sale and issue_limit_of(repositories.workspaces.get(workspace_id)) is not None


def require_room(repositories: Repositories, workspace_id: str, adding: int = 1) -> bool:
    """Refuse up front when `adding` more issues would pass the cap, answering whether the workspace is capped.

    Takes no slot, so the create that follows still decides. A caller hands the
    answer on to `create`, which then reads the workspace no second time when the
    plan has no cap.
    """
    if not is_capped(repositories, workspace_id):
        return False
    ensure_room(repositories, workspace_id, IssueResource.ISSUES, adding)
    return True


def clear_on_plan_change(repositories: Repositories, before: Workspace, after: Workspace | None) -> None:
    """Forget the issue count when a plan change lifts the cap or brings it back, so a cap starts from a fresh one.

    Nothing is counted on an uncapped plan, so a kept row would read low by the time
    the workspace came back to a capped one. Clearing on the way back as well covers a
    row that a create already under way wrote after the first clear. The switch is not
    asked, since a script may run without it while the app has it on; with it off
    nothing is capped, so any row is dropped.
    """
    if after is None:
        return
    limit = issue_limit_of(after)
    if limit is None or issue_limit_of(before) != limit:
        repositories.counters.clear_plan_usage(after.id, IssueResource.ISSUES.value)


def create(repositories: Repositories, issue: Issue, *, capped: bool | None = None) -> Issue:
    """Store a new issue within the workspace's cap, raising `ConditionFailed` when the id is taken.

    `capped` is `require_room`'s answer when the caller already asked. An id that
    is already stored is a conflict rather than a refusal even at the cap, so a
    retried import page still finds the issue it wrote. An issue that arrives
    already archived takes no slot, so a full workspace still accepts it.
    """
    if issue.archived_at is not None:
        return repositories.issues.create(issue)
    if capped is None:
        capped = is_capped(repositories, issue.workspace_id)
    if not capped:
        return repositories.issues.create(issue)
    try:
        _write(repositories, issue, repositories.issues.create_action(issue), TAKEN)
    except HTTPException as exc:
        if is_plan_limit(exc) and _stored(repositories, issue) is not None:
            raise _conflict(issue) from exc
        raise
    return issue


def reimport(repositories: Repositories, existing: Issue, updated: Issue) -> Issue:
    """Write a later import's `updated` over the `existing` issue it read, moving the count when its archive state did.

    An import can archive an issue or bring one back, since the source's dates come
    with it. Bringing one back takes a slot, so it is refused at the cap. The write is
    conditioned on the revision `existing` was read at, so the two are compared safely.
    """
    issues = repositories.issues

    def plain() -> Issue:
        """The update on its own, with nothing counted."""
        return issues.replace(updated, keep_import_batch=True)

    archived = updated.archived_at is not None
    if archived == (existing.archived_at is not None):
        return plain()
    if archived:
        if not _is_counted(repositories, updated.workspace_id):
            return plain()
        return _free(repositories, updated, issues.reimport_action(updated), plain) or updated
    if not is_capped(repositories, updated.workspace_id):
        return plain()
    _write(repositories, updated, issues.reimport_action(updated), TAKEN)
    return _stored(repositories, updated) or updated


def unarchive(
    repositories: Repositories, issue: Issue, actor_id: str, now: datetime, *, source: str | None = None
) -> Issue | None:
    """Bring one archived issue back within the cap, or `None` when it is gone, not archived or moved meanwhile."""
    issues = repositories.issues
    if not is_capped(repositories, issue.workspace_id):
        return issues.unarchive(issue, actor_id, now, source=source)
    try:
        _write(repositories, issue, issues.unarchive_action(issue, actor_id, now, source=source), TAKEN)
    except ConditionFailed:
        return None
    return _stored(repositories, issue)


def restore(
    repositories: Repositories, issue: Issue, actor_id: str, now: datetime, *, source: str | None = None
) -> Issue:
    """Take one issue out of the trash within the cap, raising `ConditionFailed` when it is not there.

    An issue that was archived when it was deleted comes back archived, so it takes no slot.
    """
    issues = repositories.issues
    if issue.archived_at is not None or not is_capped(repositories, issue.workspace_id):
        return issues.restore(issue, actor_id, now, source=source)
    _write(repositories, issue, issues.restore_action(issue, actor_id, now, source=source), TAKEN)
    return _stored(repositories, issue) or issue


def archive(
    repositories: Repositories,
    issue: Issue,
    archived_at: datetime,
    *,
    actor_id: str,
    source: str | None = None,
    expect_updated_at: datetime | None = None,
) -> Issue | None:
    """Archive one issue and free its slot, or `None` when it is gone, already archived or changed meanwhile."""
    issues = repositories.issues

    def plain() -> Issue | None:
        """The archive on its own, with nothing counted."""
        return issues.archive(issue, archived_at, actor_id=actor_id, source=source, expect_updated_at=expect_updated_at)

    if not _is_counted(repositories, issue.workspace_id):
        return plain()
    action = issues.archive_action(
        issue, archived_at, actor_id=actor_id, source=source, expect_updated_at=expect_updated_at
    )
    try:
        return _free(repositories, issue, action, plain)
    except ConditionFailed:
        return None


def soft_delete(
    repositories: Repositories, issue: Issue, actor_id: str, now: datetime, *, source: str | None = None
) -> Issue:
    """Move one issue to the trash and free its slot, raising `ConditionFailed` when it is gone or deleted."""
    issues = repositories.issues

    def plain() -> Issue:
        """The delete on its own, with nothing counted."""
        return issues.soft_delete(issue, actor_id, now, source=source)

    if issue.archived_at is not None or not _is_counted(repositories, issue.workspace_id):
        return plain()
    return _free(repositories, issue, issues.soft_delete_action(issue, actor_id, now, source=source), plain) or issue


def delete(repositories: Repositories, workspace_id: str, issue_id: str) -> bool:
    """Remove one issue row for good, freeing its slot when it still held one. Answers whether it was there."""
    issues = repositories.issues
    if _is_counted(repositories, workspace_id):
        issue = issues.get(workspace_id, issue_id, consistent=True)
        if issue is not None and issue.archived_at is None:
            try:
                _write(repositories, issue, issues.delete_live_action(workspace_id, issue_id), FREED)
                return True
            except ConditionFailed:
                pass
            except HTTPException as exc:
                if exc.status_code != status.HTTP_409_CONFLICT:
                    raise
    return issues.delete(workspace_id, issue_id)


def _is_counted(repositories: Repositories, workspace_id: str) -> bool:
    """Whether the workspace is capped and already has a count that a freed slot should move."""
    if not is_capped(repositories, workspace_id):
        return False
    return repositories.counters.plan_usage(workspace_id, IssueResource.ISSUES.value) is not None


def _write(repositories: Repositories, issue: Issue, action: Mapping[str, Any], delta: Delta) -> None:
    """Write one issue action with its count, raising `ConditionFailed` when the issue's own condition missed."""
    try:
        commit(repositories, issue.workspace_id, [action], [delta], attempts=ATTEMPTS, pause=PAUSE_SECONDS)
    except TransactionCanceled as exc:
        if exc.reasons and exc.reasons[0].get("Code") == "ConditionalCheckFailed":
            raise _conflict(issue) from exc
        raise


def _free(
    repositories: Repositories, issue: Issue, action: Mapping[str, Any], plain: Callable[[], Issue | None]
) -> Issue | None:
    """Free one slot with the write that gives it up, falling back to the write alone while the count is contended."""
    try:
        _write(repositories, issue, action, FREED)
    except HTTPException as exc:
        if exc.status_code != status.HTTP_409_CONFLICT:
            raise
        freed = plain()
        repositories.counters.clear_plan_usage(issue.workspace_id, IssueResource.ISSUES.value)
        return freed
    return _stored(repositories, issue)


def _stored(repositories: Repositories, issue: Issue) -> Issue | None:
    """The issue as it stands right now, in the trash or out of it."""
    return repositories.issues.get(issue.workspace_id, issue.issue_id, include_deleted=True, consistent=True)


def _conflict(issue: Issue) -> ConditionFailed:
    """The failed condition the repository's own write would have raised for this issue."""
    return ConditionFailed(ISSUES.suffix, key={"workspace_id": issue.workspace_id, "issue_id": issue.issue_id})
