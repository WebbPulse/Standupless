"""Unlinking a pull request a delivery linked to the wrong issue, and keeping it unlinked.

A link is decided by the events consumer from the keys a pull request names, so a
typo in a branch or a title links the wrong issue and may move it. Unlinking
deletes the link and leaves a tombstone keyed by the issue and the pull request,
which every later delivery, resync and backfill of that pull request reads before
it links or moves anything. The unlink is recorded on the issue's history with
the status the link had moved it to, and `revert_status` puts back the status the
issue held before the link first moved it, along with the cycle an automatic add
put it in after that move, as long as nobody has changed either since.

Shared by the REST route and the MCP tool, so both leave the same rows.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.db.dynamo.activity import Activity, as_activity, build_activity
from app.common.db.dynamo.github import IssueLink, PullRequestUnlink, unlink_key
from app.common.db.dynamo.issues import Issue
from app.common.issue_keys import current
from app.common.issue_rules import load_visible_issue, not_found, require_team_member
from app.common.issue_writes import update_issue
from app.domains.integrations import pr_summary
from app.domains.integrations.schemas.integrations import PullRequestUnlinkRead
from app.domains.integrations.service import link_read

UNLINK_FIELD = "github_pull_request"
"""The activity field an unlink is recorded under, with the pull request as the from value."""

AUTOMATION_ACTOR_KINDS = frozenset({"github", "system"})
"""The actor kinds a link's own status move and an automatic cycle add are recorded as."""

HISTORY_PAGES = 4
"""How many pages of an issue's history are read to find what a link moved, far past any real issue."""

HISTORY_PAGE_SIZE = 50
"""The size of one history page read while looking for what a link moved."""

CLOCK_SLACK = timedelta(minutes=1)
"""How far before the link's own stamp a history row may sit and still count as caused by it."""

RevertOutcome = Literal[
    "not_requested",
    "nothing_to_revert",
    "reverted",
    "status_changed_since",
    "prior_status_unknown",
]
"""What became of a requested status revert.

`nothing_to_revert` means the link never moved the issue; `status_changed_since`
means someone moved it after the link did, and their change is kept;
`prior_status_unknown` means the status before the move cannot be found or no
longer exists in the team."""


@dataclass(frozen=True)
class LinkMoves:
    """What one link's automation did to its issue, as far as the history shows.

    Attributes:
        prior_status_id: The status the issue held before the link first moved it,
            or `None` when it cannot be told.
        cycle_id: The cycle an automatic add put the issue in after the link moved
            it, when that is still the issue's cycle and nobody changed it since.
    """

    prior_status_id: str | None
    cycle_id: str | None


@dataclass(frozen=True)
class Unlinked:
    """The outcome of one unlink.

    Attributes:
        link: The link as it stood before it was removed.
        issue: The issue as it stands after the unlink and any revert.
        revert: What became of the status revert.
        restored_status_id: The status put back, when the revert ran.
        removed_cycle_id: The cycle the issue was taken out of, when the revert ran
            and the link's move had put it in one.
    """

    link: IssueLink
    issue: Issue
    revert: RevertOutcome
    restored_status_id: str | None
    removed_cycle_id: str | None


def pull_request_reference(link: IssueLink) -> dict[str, Any]:
    """What the history keeps about an unlinked pull request: where it lives and what it had moved.

    Args:
        link: The link being removed.

    Returns:
        The activity row's from value.
    """
    return {
        "link_id": link.link_id,
        "provider": link.provider,
        "repository": link.repository_full_name,
        "number": link.pr_number,
        "title": link.pr_title,
        "url": link.pr_url,
        "applied_status_id": link.applied_status_id,
    }


def _history(repositories: Repositories, workspace_id: str, issue_id: str, since: datetime) -> list[Activity]:
    """The issue's history rows written since a moment, newest first.

    Args:
        repositories: The repositories, for the activity table.
        workspace_id: The issue's workspace.
        issue_id: The issue.
        since: The earliest moment a row may carry and still be returned.

    Returns:
        The rows, newest first, at most `HISTORY_PAGES` pages of them.
    """
    rows: list[Activity] = []
    start_key: Mapping[str, Any] | None = None
    for _page in range(HISTORY_PAGES):
        page = repositories.activity.list_for_issue(
            workspace_id, issue_id, limit=HISTORY_PAGE_SIZE, start_key=start_key
        )
        for item in page.items:
            row = as_activity(item)
            if row.created_at < since:
                return rows
            rows.append(row)
        start_key = page.last_evaluated_key
        if not start_key:
            break
    return rows


def link_moves(repositories: Repositories, workspace_id: str, issue: Issue, link: IssueLink) -> LinkMoves:
    """What a link's automation did to its issue: the status before its first move and an automatic cycle add.

    The prior status is the one the link recorded on its first move. A link whose
    move predates that record falls back to the history: the newest automated
    status move into the status the link applied names the status it left. The
    cycle counts only while the newest cycle change since the link is the
    automatic add into the cycle the issue still sits in.

    Args:
        repositories: The repositories, for the activity table.
        workspace_id: The issue's workspace.
        issue: The issue as it stands now.
        link: The link being removed.

    Returns:
        The moves found.
    """
    history = _history(repositories, workspace_id, issue.issue_id, link.linked_at - CLOCK_SLACK)
    prior = link.prior_status_id
    if prior is None:
        moved = next(
            (
                row
                for row in history
                if row.field == "status_id"
                and row.actor_kind in AUTOMATION_ACTOR_KINDS
                and row.to_value == link.applied_status_id
            ),
            None,
        )
        prior = str(moved.from_value) if moved is not None and moved.from_value else None
    cycle_id: str | None = None
    if issue.cycle_id:
        latest = next((row for row in history if row.field == "cycle_id"), None)
        if (
            latest is not None
            and latest.actor_kind == "system"
            and latest.from_value is None
            and latest.to_value == issue.cycle_id
        ):
            cycle_id = issue.cycle_id
    return LinkMoves(prior_status_id=prior, cycle_id=cycle_id)


def _revert(
    repositories: Repositories, context: AuthzContext, issue: Issue, link: IssueLink
) -> tuple[RevertOutcome, Issue, str | None, str | None]:
    """Put back the status a link's first move left, and the cycle its automatic add chose.

    Runs the ordinary issue patch, so the revert is the caller's change in the
    history and carries the same side effects a person's status change does.

    Args:
        repositories: The repositories.
        context: The caller.
        issue: The issue as it stands now.
        link: The link being removed.

    Returns:
        The outcome, the issue after it, the status restored and the cycle left.
    """
    if link.applied_status_id is None:
        return "nothing_to_revert", issue, None, None
    if issue.status_id != link.applied_status_id:
        return "status_changed_since", issue, None, None
    moves = link_moves(repositories, context.workspace_id, issue, link)
    statuses = repositories.team_config.list_statuses(context.workspace_id, issue.team_id)
    if moves.prior_status_id is None or all(row.status_id != moves.prior_status_id for row in statuses):
        return "prior_status_unknown", issue, None, None
    patch: dict[str, Any] = {"status_id": moves.prior_status_id}
    if moves.cycle_id is not None:
        patch["cycle_id"] = None
    reverted = update_issue(repositories, context, issue, patch)
    return "reverted", reverted, moves.prior_status_id, moves.cycle_id


def unlink_pull_request(
    repositories: Repositories,
    context: AuthzContext,
    issue_id: str,
    link_id: str,
    *,
    revert_status: bool = False,
) -> Unlinked:
    """Remove one pull request from one issue and keep it from linking again.

    The tombstone is written before the link is deleted, so a delivery racing the
    unlink finds one or the other and never a gap. The caller must be able to write
    in the issue's team; a link that is not this issue's is the same 404 an
    invisible issue is.

    Args:
        repositories: The repositories.
        context: The caller.
        issue_id: The issue the pull request is linked to.
        link_id: The link's id, as the issue's `pull_requests` name it.
        revert_status: Whether to put back the status the link moved the issue from.

    Returns:
        What was removed and what became of the revert.

    Raises:
        HTTPException: 404 for an unknown issue or link, 403 or 409 when the caller
            may not write in the issue's team.
    """
    issue = load_visible_issue(repositories, context, issue_id)
    require_team_member(repositories, context, issue.team_id)
    workspace_id = context.workspace_id
    link = repositories.github.get_link(workspace_id, link_id)
    if link is None or link.issue_id != issue.issue_id:
        raise not_found()

    pr_node_id = link.link_id.removesuffix(f"#{issue.issue_id}")
    repositories.github.put_unlink(
        PullRequestUnlink(
            workspace_id=workspace_id,
            github_key=unlink_key(link.link_id),
            link_id=link.link_id,
            issue_id=issue.issue_id,
            pr_node_id=pr_node_id,
            repository_full_name=link.repository_full_name,
            pr_number=link.pr_number,
            provider=link.provider,
            unlinked_by=context.user_id,
        )
    )
    repositories.github.delete_link(workspace_id, link.link_id)
    repositories.activity.record(
        build_activity(
            workspace_id,
            issue.team_id,
            issue.issue_id,
            context.user_id,
            "field_changed",
            field=UNLINK_FIELD,
            from_value=pull_request_reference(link),
            to_value=None,
            source=context.source,
        )
    )
    pr_summary.refresh(repositories, workspace_id, issue.issue_id)

    if not revert_status:
        outcome: RevertOutcome = "nothing_to_revert" if link.applied_status_id is None else "not_requested"
        return Unlinked(link=link, issue=issue, revert=outcome, restored_status_id=None, removed_cycle_id=None)
    outcome, after, restored, cycle_id = _revert(repositories, context, issue, link)
    return Unlinked(link=link, issue=after, revert=outcome, restored_status_id=restored, removed_cycle_id=cycle_id)


def unlinked_read(repositories: Repositories, outcome: Unlinked) -> PullRequestUnlinkRead:
    """The response body for one unlink, which the route and the MCP tool both answer.

    Args:
        repositories: The repositories, for the issue's current key.
        outcome: What the unlink did.

    Returns:
        The response body.
    """
    key = current(repositories.teams, outcome.issue).key
    return PullRequestUnlinkRead(
        link=link_read(outcome.link.model_copy(update={"issue_key": key})),
        revert=outcome.revert,
        status_id=outcome.issue.status_id,
        restored_status_id=outcome.restored_status_id,
        removed_cycle_id=outcome.removed_cycle_id,
    )
